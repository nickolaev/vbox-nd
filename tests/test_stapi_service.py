"""Loopback HTTPS tests of the real router, cookies, controls and stream paths."""
import base64
from contextlib import ExitStack
from http.client import HTTPSConnection
import json
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
from gateway import auth, device, live, server, tuner
from gateway.__main__ import context

ROW = dict(frequency_khz=482000, service_id=2, name="Test\nTV", pids=[0, 17, 60])
STREAM = "/stream/482000/2"


@unittest.skipUnless(Path("/usr/bin/openssl").exists(), "OpenSSL required")
class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cls.tls = context(root, "vbox")
        cls.client_tls = ssl.create_default_context(cafile=str(root / "gateway.pem"))

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        state = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.device = device.Device(state)
        self.device.channels = {"482000/2": ROW}
        self.reboot = threading.Event()
        self.server = stack.enter_context(server.Server(("127.0.0.1", 0), self.device,
                                                       "https://vbox:8080", self.tls,
                                                       reboot=self.reboot.set))
        self.peer = self.server.server_address
        self.shadow = stack.enter_context(patch.object(auth, "account", return_value=(b"secret", False)))
        stack.enter_context(patch.object(auth, "matches", side_effect=lambda a, b: a == b))
        stack.enter_context(patch.object(server.Handler, "log_message"))
        self.cookie = ""
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(self.server.shutdown)

    def request(self, path, body=None, **headers):
        client = HTTPSConnection(*self.peer, timeout=5, context=self.client_tls)
        try:
            if self.cookie:
                headers.setdefault("Cookie", self.cookie)
            if body is not None:
                headers.setdefault("Host", "vbox:8080")
                headers.setdefault("Origin", "https://" + headers["Host"])
                headers.setdefault("Content-Type", "application/json")
                if not isinstance(body, bytes):
                    body = json.dumps(body).encode()
            client.request("GET" if body is None else "POST", path, body, headers)
            response = client.getresponse()
            self.headers = response.headers
            return response.status, response.read()
        finally:
            client.close()

    def login(self):
        self.assertEqual(self.request("/api/login", {"password": "secret"})[0], 200)
        value = self.headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, value)
        self.cookie = value.split(";")[0]

    def test_authentication_boundary_and_logout(self):
        self.assertIn(b'form class="panel" id="login"', self.request("/")[1])
        for path in ("/login.js", "/style.css"):
            self.assertEqual(self.request(path)[0], 200)
        for path in ("/api/status", "/channels.json", "/scan-status", "/playlist.m3u",
                     "/app.js", "/player.js", "/fast-player.js", "/ts-demux.js", "/mp2.js", STREAM, "/browser/482000/2"):
            self.assertEqual(self.request(path)[0], 401, path)
        for path in ("/api/scan", "/api/udp", "/api/udp/stop", "/api/reboot"):
            self.assertEqual(self.request(path, {}, Host="localhost:8080")[0], 401)
        self.assertEqual(self.request("/api/login", {"password": "wrong"})[0], 401)
        self.login()
        self.assertIn(b"Force rescan", self.request("/")[1])
        for path in ("/fast-player.js", "/ts-demux.js", "/mp2.js"):
            self.assertEqual(self.request(path)[0], 200, path)
            self.assertIn("javascript", self.headers["Content-Type"])
        self.assertEqual(json.loads(self.request("/channels.json")[1]), [ROW])
        self.assertEqual(json.loads(self.request("/api/status")[1])["channel_count"], 1)
        self.assertEqual(self.request("/api/logout", {})[0], 200)
        self.assertIn("Max-Age=0", self.headers["Set-Cookie"])
        self.assertEqual(self.request("/channels.json")[0], 401)

    def test_password_change_required_before_any_access(self):
        self.shadow.return_value = (b"secret", True)
        self.assertEqual(self.request("/api/login", {"password": "secret"})[0], 409)
        self.assertIsNone(self.headers["Set-Cookie"])
        self.assertEqual(self.request("/api/login", {"password": "secret", "new_password": "x"})[0], 422)
        self.assertEqual(self.request("/playlist.m3u", Authorization=self.basic())[0], 401)
        self.shadow.side_effect = [(b"secret", True), (b"new-password", False)]
        with patch.object(auth, "change_expired", return_value=True):
            self.assertEqual(self.request("/api/login", {"password": "secret",
                                                         "new_password": "new-password"})[0], 200)
        self.assertIn("Secure", self.headers["Set-Cookie"])

    def basic(self):
        return "Basic " + base64.b64encode(b"admin:secret").decode()

    def test_vlc_basic_limited_to_media(self):
        self.assertEqual(self.request("/playlist.m3u")[0], 401)
        self.assertIn("Basic", self.headers["WWW-Authenticate"])
        self.assertEqual(self.request("/playlist.m3u", Authorization=self.basic()),
                         (200, b"#EXTM3U\n#EXTINF:-1,Test TV\nhttps://vbox:8080/stream/482000/2\n"))
        self.assertEqual(self.request("/api/status", Authorization=self.basic())[0], 401)
        self.assertEqual(self.request("/api/scan", {}, Authorization=self.basic())[0], 401)
        with patch.object(tuner, "packets", side_effect=lambda *_: (p for p in [bytes(188)])):
            self.assertEqual(self.request(STREAM, Authorization=self.basic()), (200, bytes(188)))
        self.assertIsNone(self.device.tuner.current)

    def test_vlc_password_grants_only_playlist_and_stream_until_logout(self):
        self.assertEqual(self.request("/api/vlc", {})[0], 401)
        self.login()
        self.assertEqual(self.request("/api/vlc", {}, Origin="https://other")[0], 403)
        status, body = self.request("/api/vlc", {})
        self.assertEqual(status, 200)
        self.assertEqual(self.headers["Cache-Control"], "no-store")
        password = json.loads(body)["password"]
        cookie, self.cookie = self.cookie, ""
        basic = "Basic " + base64.b64encode(("vlc:" + password).encode()).decode()
        with patch.object(tuner, "packets", side_effect=lambda *_: (p for p in [bytes(188)])), \
                patch.object(auth, "matches") as verify:
            status, playlist = self.request("/playlist.m3u", Authorization=basic)
            self.assertEqual(status, 200)
            self.assertNotIn(password.encode(), playlist)
            self.assertIsNone(self.headers.get("Set-Cookie"))
            self.assertEqual(self.request(STREAM, Authorization=basic), (200, bytes(188)))
            self.assertEqual(self.request(STREAM)[0], 401)
            self.assertEqual(self.request(STREAM, Authorization=basic[:-4])[0], 401)
            for path in ("/api/status", "/channels.json", "/browser/482000/2"):
                self.assertEqual(self.request(path, Authorization=basic)[0], 401)
            for path in ("/api/vlc", "/api/scan", "/api/udp"):
                self.assertEqual(self.request(path, {}, Authorization=basic)[0], 401)
            self.assertEqual(self.request("/api/logout", {}, Cookie=cookie)[0], 200)
            self.assertEqual(self.request(STREAM, Authorization=basic)[0], 401)
            verify.assert_not_called()

    def test_switch_while_previous_capture_is_stalled(self):
        self.login()
        self.device.channels["490000/4"] = dict(ROW, frequency_khz=490000, service_id=4)
        # Pass each request a fresh channel socket, even when the previous
        # channel stalls. A second bridge process would block on the first step.
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run"
            run.write_text(f"""#!{sys.executable}
import socket, struct, sys
assert sys.argv[1:] == ['live']
control = socket.socket(fileno=0)
for i, freq in enumerate((482000, 490000), 1):
    tag, fds, _, _ = socket.recv_fds(control, 1, 1)
    assert tag == b'T'
    control.sendall(b'R')
    with socket.socket(fileno=fds[0]) as channel:
        header = bytearray()
        while len(header) < 112:
            block = channel.recv(112 - len(header))
            assert block, ('incomplete tune request', len(header))
            header.extend(block)
        assert struct.unpack('=28I',header) == (freq, 6, 6900, 3, 0, 17, 60) + (0,) * 21
        channel.sendall(str(i).zfill(188).encode())
        if i == 1:
            assert channel.recv(1) == b''
assert not control.recv(1)
""")
            run.chmod(0o755)
            # Keep the sending descriptor open until the simulated peer has
            # received it. macOS can discard queued data during this handoff.
            send_fds = socket.send_fds
            def transfer(control, data, fds):
                sent = send_fds(control, data, fds)
                self.assertEqual(control.recv(1), b"R")
                return sent
            first = HTTPSConnection(*self.peer, timeout=5, context=self.client_tls)
            with patch.object(live, "RUNTIME", Path(directory)), patch.object(socket, "send_fds", transfer):
                try:
                    first.request("GET", STREAM, headers={"Cookie": self.cookie})
                    response = first.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(188), b"1".zfill(188))
                    self.assertEqual(self.request("/stream/490000/4"), (200, b"2".zfill(188)))
                    self.assertEqual(response.read(), b"")
                finally:
                    first.close()
                    self.device.tuner.close()

    def test_fast_stream_is_opted_in_only_for_authenticated_browser_session(self):
        with patch.object(tuner, "packets", side_effect=lambda *args, **kwargs: (p for p in [bytes(188)])) as packets:
            self.assertEqual(self.request(STREAM + "?fast=1")[0], 401)
            self.assertEqual(self.request(STREAM + "?fast=1", Authorization=self.basic())[0], 200)
            self.assertNotIn("fast", packets.call_args.kwargs)
            self.login()
            self.assertEqual(self.request(STREAM + "?fast=1")[0], 200)
            self.assertEqual(packets.call_args.kwargs, {"fast": True})
            for path in (STREAM, STREAM + "?fast=0", STREAM + "?fast=1&pid=99"):
                self.assertEqual(self.request(path)[0], 200)
                self.assertNotIn("fast", packets.call_args.kwargs)

    def test_browser_assets_and_unsupported_stream(self):
        self.login()
        self.assertEqual(self.request("/avplayer/../service.py")[0], 404)
        with patch.object(Path, "read_bytes", return_value=b"wasm"):
            self.assertEqual(self.request("/avplayer/decode/mp3.wasm"), (200, b"wasm"))
        self.assertEqual(self.headers["Content-Type"], "application/wasm")
        self.assertEqual(self.request("/browser/482000/2")[0], 415)

    def test_scan_busy_and_origin_checks(self):
        self.login()
        with patch.object(self.device, "scan") as scan:
            for headers in ({"Origin": "https://elsewhere"}, {"Origin": "http://vbox:8080"},
                            {"Content-Type": "text/plain"}):
                self.assertEqual(self.request("/api/scan", {}, **headers)[0], 403)
            for payload, code in (({"extra": 1}, 400), (b"bad", 400), (bytes(2049), 413)):
                self.assertEqual(self.request("/api/scan", payload)[0], code)
            scan.assert_not_called()
            started, release = threading.Event(), threading.Event()
            def wait(lease):
                started.set()
                release.wait(5)
            scan.side_effect = wait
            try:
                self.assertEqual(self.request("/api/scan", {})[0], 202)
                self.assertTrue(started.wait(2))
                self.assertTrue(json.loads(self.request("/scan-status")[1])["running"])
                self.assertEqual(self.request("/api/scan", {})[0], 503)
                self.assertEqual(self.request(STREAM)[0], 503)
                self.assertEqual(self.request("/api/reboot", {"confirm": "reboot"}, Host="localhost:8081")[0], 503)
            finally:
                release.set()
        self.device.tuner.close()
        self.assertIsNone(self.device.tuner.current)

    def test_reboot_local_only_and_requires_confirmation(self):
        self.login()
        self.assertEqual(self.request("/api/reboot", {"confirm": "reboot"})[0], 403)
        self.assertEqual(self.request("/api/reboot", {}, Host="localhost:8081")[0], 400)
        self.assertFalse(self.reboot.is_set())
        self.assertEqual(self.request("/api/reboot", {"confirm": "reboot"}, Host="localhost:8081")[0], 202)
        self.assertTrue(self.reboot.wait(2))

    def test_udp_target_and_stop(self):
        self.login()
        payload = {"channel": "482000/2", "port": 1234}
        for invalid in ({"port": 80}, {"port": 65536}, {"port": True}, {"host": "elsewhere"}):
            self.assertEqual(self.request("/api/udp", {**payload, **invalid})[0], 400)
        started = threading.Event()
        def send(lease, row, address, valid):
            started.set()
            lease.stop.wait(5)
        with patch.object(tuner, "send_udp", side_effect=send) as output:
            self.assertEqual(self.request("/api/udp", payload)[0], 202)
            self.assertTrue(started.wait(2))
            self.assertEqual(output.call_args.args[2], ("127.0.0.1", 1234))
            self.assertTrue(json.loads(self.request("/api/status")[1])["udp_active"])
            self.assertEqual(self.request("/api/udp/stop", {})[0], 200)
            self.assertTrue(output.call_args.args[0].stop.is_set())
