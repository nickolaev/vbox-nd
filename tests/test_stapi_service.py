import importlib.util
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
spec = importlib.util.spec_from_file_location(
    "stapi_service", Path(__file__).resolve().parents[1] / "tools/stapi/service.py"
)
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "channels.jsonl"
        self.row = dict(frequency_khz=482000, service_id=2, name="Test\nTV",
                        pids=[0, 17, 60], modulation=4, symbol_rate=6875)
        self.path.write_text(json.dumps(self.row) + "\n")
        self.server = type("Server", (), {})()
        self.server.channels = service.load_channels(self.path)
        self.server.channel_path = self.path
        self.server.base_url = "http://vbox:8080"
        self.server.tuner = 0
        self.server.busy = threading.Lock()
        self.server.active = None

    def handler(self, path, output):
        handler = service.Handler.__new__(service.Handler)
        handler.path, handler.server, handler.wfile = path, self.server, output
        handler.connection = type("Connection", (), {"settimeout": lambda self, value: None})()
        handler.send_response = lambda status: None
        handler.send_header = lambda *args: None
        handler.end_headers = lambda: None
        return handler

    def test_playlist_uses_reachable_url_and_sanitizes_name(self):
        output = io.BytesIO()
        self.handler("/playlist.m3u", output).do_GET()
        self.assertIn(b"#EXTINF:-1,Test TV\nhttp://vbox:8080/stream/482000/2\n",
                      output.getvalue())

    def test_browser_decoder_assets_are_allowlisted_and_typed(self):
        output = io.BytesIO()
        handler = self.handler("/avplayer/decode/mp3.wasm", output)
        headers = {}
        handler.send_header = lambda name, value: headers.update({name: value})
        with patch.object(service.Path, "read_bytes", return_value=b"\0asm-test"):
            handler.do_GET()
        self.assertEqual(headers["Content-Type"], "application/wasm")
        self.assertTrue(output.getvalue().startswith(b"\0asm"))
        handler = self.handler("/avplayer/../service.py", io.BytesIO())
        errors = []
        handler.send_error = lambda code, *args: errors.append(code)
        handler.do_GET()
        self.assertEqual(errors, [404])

    def test_missing_and_empty_catalogue_reload(self):
        self.path.unlink()
        self.assertEqual(service.load_channels(self.path), {})
        output = io.BytesIO()
        self.handler("/playlist.m3u", output).do_GET()
        self.assertEqual(output.getvalue(), b"#EXTM3U\n")
        self.path.write_text(json.dumps(self.row) + "\n")
        output = io.BytesIO()
        self.handler("/playlist.m3u", output).do_GET()
        self.assertIn(b"Test TV", output.getvalue())
        self.path.write_text("")
        output = io.BytesIO()
        self.handler("/playlist.m3u", output).do_GET()
        self.assertEqual(output.getvalue(), b"#EXTM3U\n")

    def test_scan_blocks_stream(self):
        handler = self.handler("/stream/482000/2", io.BytesIO())
        errors = []
        handler.send_error = lambda code, *args: errors.append(code)
        with patch.object(service.Path, "exists", return_value=True), \
                patch.object(service.subprocess, "Popen") as popen:
            handler.do_GET()
        self.assertEqual(errors, [503])
        popen.assert_not_called()

    def test_browser_stream_selects_and_normalizes_program(self):
        row = {**self.row, "pmt_pid": 200, "pcr_pid": 60,
               "streams": [{"pid": 60, "type": 27}, {"pid": 61, "type": 15},
                           {"pid": 62, "type": 3}]}
        self.path.write_text(json.dumps(row) + "\n")
        pat = bytes([0x47, 0x40, 0x00, 0x10]) + bytes(184)
        pmt = bytes([0x47, 0x40, 200, 0x10]) + bytes(184)
        media = bytes([0x47, 0x00, 60, 0x10]) + bytes(184)
        class Pipe:
            def read(self, size): return pat
            def fileno(self): return 3
            def close(self): pass
        class Process:
            pid = 77
            stdout = Pipe()
            def poll(self): return 0
            def wait(self, timeout=None): return 0
        output = io.BytesIO()
        handler = self.handler("/browser/482000/2", output)
        with patch.object(service.Path, "exists", return_value=False), \
                patch.object(service.subprocess, "Popen", return_value=Process()) as popen, \
                patch.object(service.select, "select", return_value=([1], [], [])), \
                patch.object(service.os, "read", side_effect=[pmt[:50], pmt[50:] + media, b""]):
            handler.do_GET()
        self.assertEqual(popen.call_args.args[0][1:], ["capture", "0", "482000", "0", "0", "200", "60", "61"])
        expected = service.BrowserTS(row)
        self.assertEqual(output.getvalue(), expected.feed(pat + pmt + media))
        self.assertFalse(self.server.busy.locked())

    def test_browser_stream_rejects_unsupported_channel(self):
        handler = self.handler("/browser/482000/2", io.BytesIO())
        errors = []
        handler.send_error = lambda code, *args: errors.append(code)
        with patch.object(service.subprocess, "Popen") as popen:
            handler.do_GET()
        self.assertEqual(errors, [415])
        popen.assert_not_called()

    def test_browser_stream_waits_for_previous_tuner_shutdown(self):
        row = {**self.row, "pmt_pid": 200, "pcr_pid": 60,
               "streams": [{"pid": 60, "type": 27}, {"pid": 61, "type": 15}]}
        self.path.write_text(json.dumps(row) + "\n")
        handler = self.handler("/browser/482000/2", io.BytesIO())
        errors = []
        handler.send_error = lambda code, *args: errors.append(code)
        with patch.object(service.Path, "exists", return_value=False), \
                patch.object(service.subprocess, "Popen") as popen:
            class Busy:
                def acquire(self, **kwargs):
                    self.kwargs = kwargs
                    return False
            self.server.busy = Busy()
            handler.do_GET()
        self.assertEqual(self.server.busy.kwargs, {"timeout": 25})
        self.assertEqual(errors, [503])
        popen.assert_not_called()

    def test_scan_status_reads_first_boot_and_fallback(self):
        first = self.path.with_name("first-scan.status")
        full = self.path.with_name("full-scan.status")
        for filename, value in ((full, "complete"), (first, "partial")):
            filename.write_text(value + "\n")
            output = io.BytesIO()
            self.handler("/scan-status", output).do_GET()
            self.assertEqual(json.loads(output.getvalue())["status"], value)

    def test_invalid_channel_and_duplicate_are_rejected(self):
        for update in ({"frequency_khz": 10}, {"pids": [0, 0]},
                       {"pids": [8191]}, {"modulation": 7}, {"symbol_rate": 999}):
            self.path.write_text(json.dumps({**self.row, **update}) + "\n")
            with self.subTest(update=update), self.assertRaises(ValueError):
                service.load_channels(self.path)
        self.path.write_text((json.dumps(self.row) + "\n") * 2)
        with self.assertRaises(ValueError):
            service.load_channels(self.path)

    def test_disconnect_closes_pipe_before_signaling_and_passes_tuning(self):
        events = []

        class Pipe:
            def read(self, size): return bytes(188)
            def close(self): events.append("close")

        class Process:
            pid = 77
            stdout = Pipe()
            def poll(self): return None
            def wait(self, timeout=None): events.append("wait")

        class Disconnected:
            def write(self, data): raise BrokenPipeError()

        handler = self.handler("/stream/482000/2", Disconnected())
        with patch.object(service.subprocess, "Popen", return_value=Process()) as popen, \
                patch.object(service.select, "select", return_value=([1], [], [])), \
                patch.object(service.os, "killpg", side_effect=lambda *args: events.append("signal")):
            handler.do_GET()
        self.assertEqual(events, ["close", "signal", "wait"])
        self.assertFalse(self.server.busy.locked())
        self.assertIsNone(self.server.active)
        self.assertEqual(popen.call_args.kwargs["env"]["STAPI_MODULATION"], "4")
        self.assertEqual(popen.call_args.kwargs["env"]["STAPI_SYMBOL_RATE"], "6875")
        self.assertEqual(popen.call_args.args[0][1:], ["capture", "0", "482000", "0", "0", "17", "60"])

    def scan_handler(self):
        output = io.BytesIO()
        handler = self.handler("/api/scan", output)
        handler.client_address = ("127.0.0.1", 1234)
        handler.headers = {"Host": "localhost:8081", "Origin": "http://localhost:8081",
                           "Content-Type": "application/json", "Content-Length": "2"}
        handler.rfile = io.BytesIO(b"{}")
        handler.codes = []
        handler.send_error = lambda code, *args: handler.codes.append(code)
        handler.send_response = lambda code: handler.codes.append(code)
        return handler

    def test_scan_rejects_remote_and_cross_origin_requests(self):
        cases = [
            ("peer", "192.168.1.1"),
            ("Host", "vbox.local:8080"),
            ("Origin", "http://evil.example"),
            ("Origin", "http://127.0.0.1:8081"),
            ("Content-Type", "text/plain"),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                handler = self.scan_handler()
                if field == "peer":
                    handler.client_address = (value, 1234)
                else:
                    handler.headers[field] = value
                with patch.object(service.subprocess, "Popen") as popen:
                    handler.do_POST()
                self.assertEqual(handler.codes, [403])
                popen.assert_not_called()
        handler = self.scan_handler()
        handler.path = "/api/reboot"
        handler.do_POST()
        self.assertEqual(handler.codes, [400])

    def reboot_handler(self):
        handler = self.scan_handler()
        handler.path = "/api/reboot"
        body = b'{"confirm":"reboot"}'
        handler.rfile = io.BytesIO(body)
        handler.headers["Content-Length"] = str(len(body))
        return handler

    def test_reboot_rejects_remote_or_wrong_confirmation(self):
        handler = self.reboot_handler()
        handler.client_address = ("192.168.1.1", 1)
        with patch.object(service.subprocess, "Popen") as popen:
            handler.do_POST()
        self.assertEqual(handler.codes, [403])
        popen.assert_not_called()
        handler = self.reboot_handler()
        handler.headers["Origin"] = "http://evil.example"
        handler.do_POST()
        self.assertEqual(handler.codes, [403])
        handler = self.reboot_handler()
        handler.rfile = io.BytesIO(b'{"confirm":"restart"}')
        handler.headers["Content-Length"] = "21"
        handler.do_POST()
        self.assertEqual(handler.codes, [400])

    def test_reboot_busy_and_acknowledgement_before_launch(self):
        handler = self.reboot_handler()
        with patch.object(service.Path, "exists", return_value=True), \
                patch.object(service.subprocess, "Popen") as popen:
            handler.do_POST()
        self.assertEqual(handler.codes, [503])
        popen.assert_not_called()
        handler = self.reboot_handler()
        self.server.busy.acquire()
        try:
            with patch.object(service.Path, "exists", return_value=False):
                handler.do_POST()
            self.assertEqual(handler.codes, [503])
        finally:
            self.server.busy.release()
        handler = self.reboot_handler()
        waited = threading.Event()

        class Process:
            def wait(self):
                waited.set()

        def launch(*args, **kwargs):
            self.assertEqual(handler.codes, [202])
            self.assertEqual(handler.wfile.getvalue(), b'{"rebooting":true}')
            self.assertEqual(args[0], ["/sbin/reboot"])
            self.assertEqual(kwargs, {"start_new_session": True})
            return Process()

        with patch.object(service.Path, "exists", return_value=False), \
                patch.object(service.subprocess, "Popen", side_effect=launch):
            handler.do_POST()
        self.assertTrue(waited.wait(5))
        self.assertTrue(self.server.busy.acquire(timeout=5))
        self.server.busy.release()

    def test_scan_validates_body_and_rejects_busy(self):
        for payload, length, code in ((b'{"x":1}', "7", 400),
                                      (b"{}", "bad", 400),
                                      (b"", "1025", 413)):
            handler = self.scan_handler()
            handler.rfile = io.BytesIO(payload)
            handler.headers["Content-Length"] = length
            handler.do_POST()
            self.assertEqual(handler.codes, [code])
        handler = self.scan_handler()
        self.server.busy.acquire()
        try:
            with patch.object(service.Path, "exists", return_value=False):
                handler.do_POST()
            self.assertEqual(handler.codes, [503])
        finally:
            self.server.busy.release()
        handler = self.scan_handler()
        with patch.object(service.Path, "exists", return_value=True):
            handler.do_POST()
        self.assertEqual(handler.codes, [503])

    def test_scan_reaps_child_and_releases_lock(self):
        finished = threading.Event()
        release = threading.Event()

        class Process:
            def wait(self):
                release.wait(5)
                finished.set()

        handler = self.scan_handler()
        with patch.object(service.Path, "exists", return_value=False), \
                patch.object(service.subprocess, "Popen", return_value=Process()) as popen:
            handler.do_POST()
            self.assertEqual(handler.codes, [202])
            self.assertTrue(self.server.busy.locked())
            self.assertTrue(popen.call_args.kwargs["start_new_session"])
            release.set()
            self.assertTrue(finished.wait(5))
            self.assertTrue(self.server.busy.acquire(timeout=5))
            self.server.busy.release()

    def test_scan_launch_failure_releases_lock(self):
        handler = self.scan_handler()
        with patch.object(service.Path, "exists", return_value=False), \
                patch.object(service.subprocess, "Popen", side_effect=OSError):
            handler.do_POST()
        self.assertEqual(handler.codes, [500])
        self.assertFalse(self.server.busy.locked())


if __name__ == "__main__":
    unittest.main()
