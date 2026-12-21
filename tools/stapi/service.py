#!/usr/bin/env python3
"""Serve a scanned JSON-lines channel list and one MPEG-TS stream at a time."""
import argparse
import json
import os
import re
import socket
from pathlib import Path
import select
import signal
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from browser_ts import BrowserTS


def load_channels(path):
    channels = {}
    try:
        source = open(path, encoding="utf-8")
    except FileNotFoundError:
        return channels
    with source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            frequency, sid = row["frequency_khz"], row["service_id"]
            pids = row.get("pids", [])
            modulation = row.get("modulation", 6)
            symbol_rate = row.get("symbol_rate", 6900)
            if (not isinstance(frequency, int) or not 50000 <= frequency <= 862000
                    or not isinstance(sid, int) or not 1 <= sid <= 65535
                    or not 1 <= len(pids) <= 24 or len(set(pids)) != len(pids)
                    or any(not isinstance(p, int) or not 0 <= p < 8191 for p in pids)
                    or modulation not in (4, 6) or not isinstance(symbol_rate, int)
                    or not 1000 <= symbol_rate <= 7500):
                raise ValueError("invalid channel entry")
            key = f"{frequency}/{sid}"
            if key in channels:
                raise ValueError(f"duplicate service {key}")
            channels[key] = row
    return channels


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, channels, base_url, tuner, channel_path):
        super().__init__(address, Handler)
        self.channels = channels
        self.channel_path = channel_path
        self.base_url = base_url.rstrip("/")
        self.tuner = tuner
        self.busy = threading.Lock()
        self.active = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def respond(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            channels = load_channels(self.server.channel_path)
            self.server.channels = channels
        except (OSError, ValueError, KeyError, TypeError):
            pass
        path = urlsplit(self.path).path
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/mpegts.min.js": ("mpegts.min.js", "text/javascript; charset=utf-8"),
                  "/mpegts.LICENSE": ("mpegts.LICENSE", "text/plain; charset=utf-8"),
                  "/mpegts.js.LICENSE.txt": ("mpegts.js.LICENSE.txt", "text/plain; charset=utf-8"),
                  "/mpegts.dependencies.LICENSE": ("mpegts.dependencies.LICENSE", "text/plain; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        if path in assets:
            name, content_type = assets[path]
            try:
                body = (Path(__file__).resolve().with_name("web") / name).read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.respond(200, content_type, body)
            return
        if re.fullmatch(r"/avplayer/(?:avplayer\.js|[0-9]+\.avplayer\.js|decode/(?:mpeg2video|h264|mp3|aac)\.wasm|resample/resample\.wasm|stretchpitch/stretchpitch\.wasm)", path):
            try:
                body = (Path(__file__).resolve().with_name("web") / path.lstrip("/")).read_bytes()
            except OSError:
                self.send_error(404)
                return
            content_type = "application/wasm" if path.endswith(".wasm") else "text/javascript; charset=utf-8"
            self.respond(200, content_type, body)
            return
        if path == "/api/status":
            scan = "not started"
            for name in ("first-scan.status", "full-scan.status"):
                try:
                    scan = Path(self.server.channel_path).with_name(name).read_text().strip()[:256]
                    break
                except OSError:
                    continue
            try:
                uptime = float(Path("/proc/uptime").read_text().split()[0])
            except (OSError, ValueError, IndexError):
                uptime = None
            disk = os.statvfs("/")
            swap_total = swap_free = 0
            try:
                for line in Path("/proc/meminfo").read_text().splitlines():
                    if line.startswith("SwapTotal:"):
                        swap_total = int(line.split()[1]) * 1024
                    elif line.startswith("SwapFree:"):
                        swap_free = int(line.split()[1]) * 1024
            except (OSError, ValueError, IndexError):
                swap_total = swap_free = None
            body = json.dumps({"hostname": socket.gethostname(), "uptime_seconds": uptime,
                               "disk_total_bytes": disk.f_blocks * disk.f_frsize,
                               "disk_free_bytes": disk.f_bavail * disk.f_frsize,
                               "swap_total_bytes": swap_total, "swap_free_bytes": swap_free,
                               "scan_status": scan,
                               "scan_running": Path("/run/vbox-stapi-scanning").exists(),
                               "channel_count": len(self.server.channels),
                               "tuner_busy": self.server.busy.locked()}).encode()
            self.respond(200, "application/json", body)
            return
        if path == "/scan-status":
            status = "not started"
            for name in ("first-scan.status", "full-scan.status"):
                status_path = Path(self.server.channel_path).with_name(name)
                try:
                    status = status_path.read_text(encoding="utf-8").strip()[:256]
                    break
                except OSError:
                    continue
            body = json.dumps({"running": Path("/run/vbox-stapi-scanning").exists(),
                               "status": status}).encode()
            self.respond(200, "application/json", body)
            return
        if path == "/playlist.m3u":
            lines = ["#EXTM3U"]
            for key, row in self.server.channels.items():
                name = str(row.get("name") or row["service_id"]).replace("\n", " ").replace("\r", " ")
                lines.extend([f"#EXTINF:-1,{name}", f"{self.server.base_url}/stream/{key}"])
            self.respond(200, "audio/x-mpegurl; charset=utf-8", ("\n".join(lines) + "\n").encode())
            return
        if path == "/channels.json":
            self.respond(200, "application/json", json.dumps(list(self.server.channels.values())).encode())
            return
        browser_stream = path.startswith("/browser/")
        key = (path.removeprefix("/browser/") if browser_stream else
               path.removeprefix("/stream/") if path.startswith("/stream/") else "")
        row = self.server.channels.get(key)
        if row is None:
            self.send_error(404)
            return
        normalizer = None
        if browser_stream:
            try:
                normalizer = BrowserTS(row)
            except (KeyError, TypeError, ValueError):
                self.send_error(415, "No supported browser video and audio tracks")
                return
        if Path("/run/vbox-stapi-scanning").exists():
            self.send_error(503, "Channel scan in progress")
            return
        # A browser switching channels first disconnects the old stream. Give
        # the tuner process time to finish its shutdown before starting again.
        acquired = (self.server.busy.acquire(timeout=25) if browser_stream else
                    self.server.busy.acquire(blocking=False))
        if not acquired:
            self.send_error(503, "Tuner busy")
            return
        if Path("/run/vbox-stapi-scanning").exists():
            self.server.busy.release()
            self.send_error(503, "Channel scan in progress")
            return
        process = None
        try:
            run = str(Path(__file__).resolve().with_name("run"))
            command = [run, "capture", str(self.server.tuner), str(row["frequency_khz"]),
                       "0", *map(str, normalizer.pids if normalizer else row["pids"])]
            env = dict(os.environ, STAPI_MODULATION=str(row.get("modulation", 6)),
                       STAPI_SYMBOL_RATE=str(row.get("symbol_rate", 6900)))
            process = subprocess.Popen(command, stdout=subprocess.PIPE, start_new_session=True, env=env)
            self.server.active = process
            if not select.select([process.stdout], [], [], 40)[0]:
                self.send_error(504, "Tuner startup timed out")
                return
            first = process.stdout.read(188)
            if len(first) != 188:
                self.send_error(502, "Tuner did not produce transport packets")
                return
            self.connection.settimeout(10)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(normalizer.feed(first) if normalizer else first)
            while True:
                chunk = os.read(process.stdout.fileno(), 188 * 32)
                if not chunk:
                    break
                data = normalizer.feed(chunk) if normalizer else chunk
                if data:
                    self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            if process:
                # Close the pipe before waiting. A slow or disconnected client
                # can leave the capture process blocked while writing to it.
                process.stdout.close()
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            self.server.active = None
            self.server.busy.release()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/scan", "/api/reboot"):
            self.send_error(404)
            return
        host = self.headers.get("Host", "")
        authority = host.rsplit(":", 1)
        if (self.client_address[0] != "127.0.0.1" or len(authority) != 2
                or authority[0] not in ("localhost", "127.0.0.1")
                or not authority[1].isdigit()
                or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"):
            self.send_error(403, "Use an authenticated SSH tunnel to localhost")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if length < 0 or length > 1024:
            self.send_error(413)
            return
        try:
            body = json.loads(self.rfile.read(length))
            if body != ({"confirm": "reboot"} if path == "/api/reboot" else {}):
                raise ValueError()
        except (ValueError, UnicodeDecodeError):
            self.send_error(400)
            return
        if Path("/run/vbox-stapi-scanning").exists() or not self.server.busy.acquire(False):
            self.send_error(503, "Tuner busy")
            return
        if path == "/api/reboot":
            # Start after sending the acknowledgement, without a shell.
            try:
                self.respond(202, "application/json", b'{"rebooting":true}')
                self.wfile.flush()
                process = subprocess.Popen(["/sbin/reboot"], start_new_session=True)
            except OSError as exc:
                self.log_error("Could not request reboot: %s", exc)
                self.server.busy.release()
                return
            def finish_reboot():
                try:
                    process.wait()
                finally:
                    self.server.busy.release()
            threading.Thread(target=finish_reboot, daemon=True).start()
            return
        try:
            process = subprocess.Popen([str(Path(__file__).resolve().with_name("full-scan.sh"))],
                                       start_new_session=True)
        except OSError:
            self.server.busy.release()
            self.send_error(500, "Could not start scan")
            return

        def finish():
            try:
                process.wait()
            finally:
                self.server.busy.release()
        threading.Thread(target=finish, daemon=True).start()
        self.respond(202, "application/json", b'{"started":true}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channels", required=True, help="scan.py JSON-lines output")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--base-url", required=True, help="URL reachable by playlist clients")
    parser.add_argument("--tuner", type=int, choices=[0, 1], default=0)
    args = parser.parse_args()
    channels = load_channels(args.channels)
    server = Server((args.bind, args.port), channels, args.base_url, args.tuner, args.channels)
    def stop(_signum, _frame):
        process = server.active
        if process and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
