"""One tuner lease shared by scans, browser playback and external players."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
import select
import signal
import socket
import subprocess
import threading
import time

from .live import LiveBridge
from .buffered import BufferedBridge
from .priority import streaming_priority

IDLE_SECONDS = 10


@dataclass
class Lease:
    kind: str
    owner: str
    connection: socket.socket | None = None
    bridge: LiveBridge | None = None
    stop: threading.Event = field(default_factory=threading.Event)

    def cancel(self):
        self.stop.set()
        if self.connection is not None:
            # Wake a writer whose player stopped reading before switching.
            # Leave TLS bookkeeping and close to the owning handler.
            try:
                socket.socket.shutdown(self.connection, socket.SHUT_WR)
            except OSError:
                pass


class Tuner:
    def __init__(self, bridge=None):
        self.condition = threading.Condition()
        self.current = None
        self.pending = None
        self.closed = False
        self.bridge = bridge if bridge is not None else LiveBridge()
        self.idle_timer = None

    def _expire(self):
        with self.condition:
            if self.idle_timer is threading.current_thread():
                self.idle_timer = None
                self.bridge.close()

    def _cancel_timer(self):
        if self.idle_timer:
            self.idle_timer.cancel()
            self.idle_timer = None

    def acquire(self, kind, owner="", *, connection=None):
        """Only the newest switch from the same viewer may replace a stream."""
        lease = Lease(kind, owner, connection)
        with self.condition:
            active = self.current or self.pending
            if self.closed:
                return None
            if active:
                if not owner or active.owner != owner:
                    return None
                active.cancel()
                self.pending = lease
                self.condition.notify_all()
                self.condition.wait_for(
                    lambda: self.current is None or self.pending is not lease, timeout=10)
                if self.pending is not lease:
                    return None
                self.pending = None
                if self.current or self.closed:
                    return None
            self._cancel_timer()
            if kind in ("stream", "udp"):
                lease.bridge = self.bridge
            else:
                # The scanner uses the one-shot adapter and needs its flock.
                self.bridge.close()
            self.current = lease
            return lease

    def release(self, lease):
        with self.condition:
            if self.current is lease:
                self.current = None
                if lease.bridge and not self.closed:
                    self.idle_timer = threading.Timer(IDLE_SECONDS, self._expire)
                    self.idle_timer.daemon = True
                    self.idle_timer.start()
                self.condition.notify_all()

    def cancel(self, owner, kind=None):
        with self.condition:
            for lease in (self.current, self.pending):
                if lease and lease.owner == owner and (not kind or lease.kind == kind):
                    lease.cancel()
                    if lease is self.pending:
                        self.pending = None
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self._cancel_timer()
            self.closed = True
            self.pending = None
            if self.current:
                self.current.cancel()
            self.condition.notify_all()
            self.condition.wait_for(lambda: self.current is None, timeout=10)
            self.bridge.close()


def terminate(process):
    """Stop the whole process group and reap before the next tuner user."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def packets(lease, row, normalizer=None, connection=None, fast=False):
    """Keep capture and the caller's HTTP/UDP writes at streaming priority.

    The caller must consume and close this generator on the same thread.
    """
    with streaming_priority():
        yield from _packets(lease, row, normalizer, connection, fast)


def _packets(lease, row, normalizer=None, connection=None, fast=False):
    """Reassemble whole TS packets and watch for cancellation during tuning."""
    pids = normalizer.pids if normalizer else row["pids"]
    if lease.stop.is_set():
        return
    if isinstance(lease.bridge, BufferedBridge) and (normalizer is not None or lease.kind != "stream"):
        # Keep browser normalization and continuous UDP on their established
        # live capture path. The historical burst is intended for VLC HTTPS.
        channel = lease.bridge.open_uncached(row, pids)
    elif fast and isinstance(lease.bridge, BufferedBridge):
        channel = lease.bridge.open(row, pids, fast=True)
    else:
        channel = lease.bridge.open(row, pids)
    try:
        pending = b""
        received = False
        deadline = time.monotonic() + 40
        readers = [channel]
        if connection is not None:
            readers.append(connection)
        while not lease.stop.is_set():
            if time.monotonic() >= deadline:
                raise TimeoutError("no tuner data")
            ready, _, _ = select.select(readers, [], [], 0.25)
            if lease.stop.is_set():
                return
            if connection in ready:  # no additional HTTP/1.0 requests on this socket
                return
            if not ready:
                continue
            # Unix stream reads return available data promptly. A larger
            # maximum also lets a warm-cache burst use fewer TLS writes.
            block = channel.recv(188 * 128)
            if not block:
                # If an experimental cached capture cannot produce even its
                # first access point, retry via the ordinary single tuner.
                # Never splice a new tune into a response already started.
                if (not received and not lease.stop.is_set()
                        and isinstance(lease.bridge, BufferedBridge)
                        and lease.bridge.mode == "buffered"):
                    channel.close()
                    channel = lease.bridge.open_uncached(row, pids)
                    readers[0] = channel
                    pending = b""
                    deadline = time.monotonic() + 40
                    continue
                return
            received = True
            data = pending + block
            size = len(data) // 188 * 188
            pending = data[size:]
            if size:
                deadline = time.monotonic() + 15
                yield normalizer.feed(data[:size]) if normalizer else data[:size]
    finally:
        channel.close()
        if time.monotonic() >= deadline:
            # A wedged driver must not hold up all following requests.
            lease.bridge.close()


def send_udp(lease, row, address, valid):
    """Send at most seven 188-byte packets per unicast datagram."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as output:
        output.settimeout(2)
        check_at = 0
        stream = packets(lease, row)
        try:
            for block in stream:
                if time.monotonic() >= check_at:
                    if not valid():
                        return
                    check_at = time.monotonic() + 5
                for pos in range(0, len(block), 1316):
                    output.sendto(block[pos:pos + 1316], address)
        finally:
            stream.close()
