"""Device actions and status. First boot and manual rescan share one job."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading

from . import RUNTIME, catalogue
from .buffered import BufferedBridge, MAX_PROGRAMMES
from .live import LiveBridge
from .tuner import Tuner, terminate


class Device:
    def __init__(self, state):
        self.state = state
        self.path = state / "services.jsonl"
        self.channels = catalogue.load_channels(self.path)
        self.tuner = Tuner(self._bridge())
        self.status = state / "scan.status"
        self.complete = state / "first-scan.complete"

    def _bridge(self):
        # Experimental administrator-selected programmes. A missing or
        # stale selection leaves the established single-tuner path available.
        config = self.state / "buffered-channels.json"
        try:
            groups = json.loads(config.read_text())
            if (not isinstance(groups, list) or not 1 <= len(groups) <= 2 or
                    any(not isinstance(group, list) or not 1 <= len(group) <= MAX_PROGRAMMES
                        or any(not isinstance(key, str) for key in group) for group in groups)):
                raise ValueError("expected one or two groups of channel keys")
            return BufferedBridge([[self.channels[key] for key in group] for group in groups])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"Buffered channel configuration ignored: {exc}", file=sys.stderr)
        return LiveBridge()

    def start(self, kind, action, owner=""):
        lease = self.tuner.acquire(kind, owner)
        if not lease:
            return False

        def run():
            try:
                action(lease)
            finally:
                self.tuner.release(lease)

        try:
            threading.Thread(target=run, daemon=True).start()
        except RuntimeError:
            self.tuner.release(lease)
            raise
        return True

    def first_scan(self):
        if not self.complete.exists():
            self.start("scan", self.scan)

    def scan(self, lease):
        self.status.write_text("scanning\n")
        result = "failed"
        try:
            if not Path("/dev/stapi/stfrontend_ioctl").is_char_device():
                raise OSError("STAPI frontend device unavailable")
            with tempfile.TemporaryFile(mode="w+", dir=self.state) as pending, \
                    (self.state / "scan.log").open("w") as log:
                process = subprocess.Popen(
                    [sys.executable, "-u", "-m", "gateway.scan", "0", "--table",
                     RUNTIME / "DvbcChannelTable.lst"], cwd=RUNTIME, stdout=pending,
                    stderr=log, start_new_session=True)
                while process.poll() is None:
                    if lease.stop.wait(0.25):
                        terminate(process)
                        return
                if lease.stop.is_set() or process.returncode not in (0, 1):
                    return
                pending.seek(0)
                usable = catalogue.publish(pending, self.path, process.returncode == 0)
                self.channels = catalogue.load_channels(self.path)
                self.tuner.bridge = self._bridge()
                if usable or process.returncode == 0:
                    self.complete.touch()
                result = "complete" if process.returncode == 0 else "partial"
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"Scan failed: {exc}", file=sys.stderr)
        finally:
            self.status.write_text(result + "\n")

    def scan_status(self):
        active = self.tuner.current
        try:
            status = self.status.read_text().strip()[:256]
        except OSError:
            status = "not started"
        return {"running": bool(active and active.kind == "scan"), "status": status}

    def info(self, owner):
        scan = self.scan_status()
        active = self.tuner.current
        try:
            uptime = float(Path("/proc/uptime").read_text().split()[0])
        except (OSError, ValueError, IndexError):
            uptime = None
        disk = os.statvfs("/")
        swap = {}
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith(("SwapTotal:", "SwapFree:")):
                    name, size, *_ = line.split()
                    swap[name] = int(size) * 1024
        except (OSError, ValueError):
            pass
        return dict(hostname=socket.gethostname(), uptime_seconds=uptime,
                    disk_total_bytes=disk.f_blocks * disk.f_frsize,
                    disk_free_bytes=disk.f_bavail * disk.f_frsize,
                    swap_total_bytes=swap.get("SwapTotal:"), swap_free_bytes=swap.get("SwapFree:"),
                    scan_status=scan["status"], scan_running=scan["running"],
                    channel_count=len(self.channels), tuner_busy=active is not None,
                    udp_active=bool(active and active.kind == "udp" and active.owner == owner))
