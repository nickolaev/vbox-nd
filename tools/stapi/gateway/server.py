"""Authenticated HTTPS routes for the TV gateway."""
import base64
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import socket
import ssl
import subprocess
import threading
import time

from . import RUNTIME, catalogue, tuner
from .auth import Auth, LIFETIME
from .browser_ts import BrowserTS

COOKIE = "__Host-vbox"
FLAGS = "Path=/; Secure; HttpOnly; SameSite=Strict"
ASSETS = {"app.js", "player.js", "fast-player.js", "ts-demux.js", "mp2.js", "mpegts.min.js", "mpegts.LICENSE",
          "mpegts.js.LICENSE.txt", "mpegts.dependencies.LICENSE"}
DECODER = re.compile(r"avplayer/(?:avplayer\.js|[0-9]+\.avplayer\.js|decode/(?:mpeg2video|h264|mp3|aac)\.wasm|resample/resample\.wasm|stretchpitch/stretchpitch\.wasm)")
TYPES = {"js": "text/javascript", "css": "text/css", "html": "text/html", "wasm": "application/wasm"}


class Server(ThreadingHTTPServer):
    def __init__(self, address, device, base_url, tls, *, reboot):
        self.device = device
        self.base_url = base_url.rstrip("/")
        self.auth = Auth()
        self.tls = tls
        self.reboot = reboot
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(10)
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # Do the TLS handshake off the accept loop.
            with self.tls.wrap_socket(request, server_side=True) as secure:
                self.finish_request(secure, address)
                # Send the response before closing even if we rejected an
                # oversized body without reading it.
                try:
                    secure.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        except (ConnectionError, TimeoutError, ssl.SSLError):
            pass
        finally:
            request.close()
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "VBox"
    sys_version = ""

    def log_request(self, code="-", size="-"):
        # Status polling is frequent and /run is RAM-backed. Do not retain URLs.
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def respond(self, code, body=b"", mime="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def asset(self, name):
        try:
            data = (RUNTIME / "web" / name).read_bytes()
        except OSError:
            return self.send_error(404)
        self.respond(200, data, TYPES.get(name.split(".")[-1], "text/plain"))

    def token(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return jar[COOKIE].value if COOKIE in jar else ""

    def external_login(self):
        scheme, _, value = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "basic":
            try:
                user, _, password = base64.b64decode(value, validate=True).decode().partition(":")
                if user == "vlc":
                    owner = self.server.auth.vlc_owner(self.client_address[0], password)
                    if owner:
                        return owner, password
                elif user == "admin":
                    result, _ = self.server.auth.login(self.client_address[0], password, session=False)
                    if result == 200:
                        return "", None
                    if result == 429:
                        return self.respond(429)
            except ValueError:
                pass
        self.respond(401, headers=[("WWW-Authenticate", 'Basic realm="VBox TV", charset="UTF-8"')])

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path in ("/login.js", "/style.css"):
            return self.asset(path[1:])
        token = self.token()
        authenticated = self.server.auth.valid(token)
        if path == "/":
            return self.asset("index.html" if authenticated else "login.html")
        vlc_password = None
        if not authenticated:
            if path != "/playlist.m3u" and not path.startswith("/stream/"):
                return self.respond(401)
            grant = self.external_login()
            if grant is None:
                return
            token, vlc_password = grant
        name = path[1:]
        if name in ASSETS or DECODER.fullmatch(name):
            return self.asset(name)
        device = self.server.device
        if path == "/api/status":
            return self.respond(200, json.dumps(device.info(token)).encode())
        if path == "/scan-status":
            return self.respond(200, json.dumps(device.scan_status()).encode())
        if path == "/playlist.m3u":
            return self.respond(200, catalogue.playlist(device.channels, self.server.base_url),
                                "audio/x-mpegurl; charset=utf-8")
        if path == "/channels.json":
            return self.respond(200, json.dumps(list(device.channels.values())).encode())
        if path.startswith(("/stream/", "/browser/")):
            row = device.channels.get(path.split("/", 2)[2])
            if row:
                return self.stream(row, path.startswith("/browser/"), token, vlc_password,
                                   fast=(authenticated and path.startswith("/stream/")
                                         and self.path.partition("?")[2] == "fast=1"))
        self.send_error(404)

    def stream(self, row, browser, token, vlc_password, fast=False):
        try:
            normalizer = BrowserTS(row) if browser else None
        except (KeyError, TypeError, ValueError):
            return self.send_error(415, "Unsupported browser tracks")
        manager = self.server.device.tuner
        lease = manager.acquire("stream", token or "vlc:" + self.client_address[0],
                                connection=self.connection)
        if not lease:
            return self.send_error(503, "Tuner busy")
        stream = (tuner.packets(lease, row, normalizer, self.connection, fast=True) if fast else
                  tuner.packets(lease, row, normalizer, self.connection))
        started = False
        check_at = time.monotonic() + 5
        try:
            for data in stream:
                if token and time.monotonic() >= check_at:
                    auth = self.server.auth
                    if vlc_password is not None:
                        if auth.vlc_owner(self.client_address[0], vlc_password) != token:
                            return
                    elif not auth.valid(token):
                        return
                    check_at = time.monotonic() + 5
                if not started:
                    self.connection.settimeout(3)
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp2t")
                    self.end_headers()
                    started = True
                self.wfile.write(data)
            if not started and not lease.stop.is_set():
                self.send_error(502, "No transport packets")
        except (OSError, ValueError) as exc:
            if not started and not lease.stop.is_set():
                self.send_error(504 if isinstance(exc, TimeoutError) else 502)
        finally:
            try:
                stream.close()
            finally:
                manager.release(lease)

    def do_POST(self):
        # Consume bounded request bodies before returning even a 401/403.
        # Linux may otherwise reset the connection with unread TLS records.
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.respond(400)
        if not 0 <= length <= 2048:
            return self.respond(413)
        body = self.rfile.read(length)
        if len(body) != length:
            return self.respond(400)
        host = self.headers.get("Host", "")
        if (not host or self.headers.get("Origin") != "https://" + host
                or self.headers.get("Content-Type") != "application/json"):
            return self.respond(403)
        if self.path == "/api/reboot" and (self.client_address[0] != "127.0.0.1"
                or not re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::[0-9]+)?", host)):
            return self.respond(403)
        token = self.token()
        auth = self.server.auth
        if self.path != "/api/login" and not auth.valid(token):
            return self.respond(401)
        try:
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            return self.respond(400)
        device = self.server.device
        if self.path == "/api/login":
            if set(data) not in ({"password"}, {"password", "new_password"}):
                return self.respond(400)
            try:
                code, token = auth.login(self.client_address[0], data["password"], data.get("new_password"))
            except (OSError, subprocess.SubprocessError, ValueError):
                return self.respond(503)
            if code != 200:
                return self.respond(code)
            return self.respond(200, b"{}", headers=[("Set-Cookie", f"{COOKIE}={token}; {FLAGS}; Max-Age={LIFETIME}")])
        if self.path == "/api/vlc" and not data:
            password = auth.issue_vlc(token, self.client_address[0])
            if password is None:
                return self.respond(401)
            return self.respond(200, json.dumps({"password": password}).encode())
        if self.path == "/api/logout" and not data:
            auth.logout(token)
            device.tuner.cancel(token)
            return self.respond(200, b"{}", headers=[("Set-Cookie", f"{COOKIE}=; {FLAGS}; Max-Age=0")])
        if self.path == "/api/udp/stop" and not data:
            device.tuner.cancel(token, "udp")
            return self.respond(200, b"{}")
        if self.path == "/api/udp" and set(data) == {"channel", "port"}:
            port = data["port"]
            if type(port) is not int or not 1024 <= port <= 65535 or not isinstance(data["channel"], str):
                return self.respond(400)
            row = device.channels.get(data["channel"])
            if not row:
                return self.respond(404)
            address = (self.client_address[0], port)
            started = device.start("udp", lambda lease: tuner.send_udp(
                lease, row, address, lambda: auth.valid(token)), token)
        elif self.path == "/api/scan" and not data:
            started = device.start("scan", device.scan)
        elif self.path == "/api/reboot" and data == {"confirm": "reboot"}:
            lease = device.tuner.acquire("reboot")
            if not lease:
                return self.respond(503)
            try:
                self.respond(202, b'{"rebooting":true}')
                self.wfile.flush()
                self.server.reboot()
            finally:
                device.tuner.release(lease)
            return
        else:
            return self.respond(400)
        if not started:
            return self.respond(503)
        self.respond(202, b'{"started":true}')
