"""A private SH4 bridge process, shared across consecutive playback requests."""
import select
import socket
import struct
import subprocess

from . import RUNTIME
from .priority import streaming_priority


class LiveBridge:
    """The tuner serializes open/close. Each data socket belongs to one lease."""

    def __init__(self):
        self.process = None
        self.control = None
        self.mode = None

    def _start(self, mode):
        if (self.control is not None and self.mode == mode
                and not select.select([self.control], [], [], 0)[0]):
            return False
        self.close()
        control, child = socket.socketpair()
        self.control = control
        try:
            control.settimeout(2)
            with child, streaming_priority():
                self.process = subprocess.Popen([str(RUNTIME / "run"), mode],
                                                stdin=child, start_new_session=True)
        except BaseException:
            self.close()
            raise
        self.mode = mode
        return True

    def _channel(self, tag, header):
        client, endpoint = socket.socketpair()
        try:
            with endpoint:
                client.sendall(header)
                socket.send_fds(self.control, [tag], [endpoint.fileno()])
            return client
        except BaseException:
            client.close()
            self.close()
            raise

    def open(self, row, pids):
        if not 1 <= len(pids) <= 24:
            raise ValueError("invalid PID count")
        # live.c reads this native-endian header before sending TS in reverse.
        header = struct.pack("=28I", row["frequency_khz"], row.get("modulation", 6),
                             row.get("symbol_rate", 6900), len(pids), *pids, *([0] * (24 - len(pids))))
        # The control socket is write-only. Readability means EOF, possibly
        # several seconds before the failed process finishes SDK teardown.
        self._start("live")
        return self._channel(b"T", header)

    def close(self):
        if self.control is not None:
            self.control.close()
        if self.process is not None:
            try:
                # Closing the control socket requests full vendor SDK cleanup.
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = self.control = self.mode = None
