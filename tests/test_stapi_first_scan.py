"""First boot, retry and manual rescans share the same publishing rules."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
from gateway import catalogue, device, tuner

ROW = dict(frequency_khz=482000, service_id=2, pids=[0, 17, 60])


class ScanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.device = device.Device(Path(tmp.name))
        self.path = self.device.path
        self.path.touch()
        self.lease = tuner.Lease("scan", "")

    def simulate(self, code, *rows):
        def launch(*args, **kwargs):
            for row in rows:
                print(json.dumps(row), file=kwargs["stdout"])
            return Mock(returncode=code, poll=lambda: code)
        with patch.object(Path, "is_char_device", return_value=True), \
                patch.object(device.subprocess, "Popen", side_effect=launch):
            self.device.scan(self.lease)
        return self.device.scan_status()["status"]

    def test_partial_filters_incomplete_and_preserves_known_good(self):
        self.assertEqual(self.simulate(1, ROW, {"service_id": 1}), "partial")
        self.assertEqual(json.loads(self.path.read_text()), ROW)
        self.assertTrue(self.device.complete.exists())
        new = dict(ROW, service_id=3)
        self.assertEqual(self.simulate(1, new), "partial")
        self.assertEqual(json.loads(self.path.read_text()), ROW)
        self.assertEqual(self.simulate(0), "complete")
        self.assertEqual(json.loads(self.path.read_text()), ROW)
        self.assertEqual(self.simulate(0, new), "complete")
        self.assertEqual(self.device.channels, {"482000/3": new})
        with patch.object(self.device, "start") as start:
            self.device.first_scan()
            start.assert_not_called()

    def test_failed_or_interrupted_scan_does_not_replace_catalogue(self):
        self.path.write_text(json.dumps(ROW))
        for code, rows in [(-15, [ROW]), (2, []), (0, [dict(ROW, pids=[8191])]), (0, [ROW, ROW])]:
            self.assertEqual(self.simulate(code, *rows), "failed")
            self.assertEqual(self.path.read_text(), json.dumps(ROW))
            self.assertFalse(self.device.complete.exists())

    def test_missing_frontend_is_retryable(self):
        with patch.object(Path, "is_char_device", return_value=False):
            self.device.scan(self.lease)
        self.assertEqual(self.device.scan_status(), {"running": False, "status": "failed"})
        with patch.object(self.device, "start") as start:
            self.device.first_scan()
            start.assert_called_once_with("scan", self.device.scan)

    def test_empty_scan_retries_only_after_failure(self):
        self.assertEqual(self.simulate(1), "partial")
        self.assertFalse(self.device.complete.exists())
        self.assertEqual(self.simulate(0), "complete")
        self.assertTrue(self.device.complete.exists())
        self.assertEqual(self.path.read_text(), "")

    def test_invalid_channel_and_duplicate_are_rejected(self):
        for update in ({"frequency_khz": 10}, {"pids": [0, 0]}, {"pids": [True]},
                       {"pids": [8191]}, {"modulation": 7}, {"symbol_rate": 999}):
            self.path.write_text(json.dumps({**ROW, **update}) + "\n")
            with self.subTest(update=update), self.assertRaises(ValueError):
                catalogue.load_channels(self.path)
        self.path.write_text((json.dumps(ROW) + "\n") * 2)
        with self.assertRaises(ValueError):
            catalogue.load_channels(self.path)
        self.path.unlink()
        self.assertEqual(catalogue.load_channels(self.path), {})
