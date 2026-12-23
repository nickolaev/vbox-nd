import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stapi_image


class TunerImage(unittest.TestCase):
    def test_new_image_installs_empty_catalogue_and_scan(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            root = path / "root"
            (root / "etc").mkdir(parents=True)
            (root / "etc/inittab").write_text("")
            bridge = path / "bridge"
            bridge.write_bytes(b"test bridge")
            data = b"firmware table"
            digest = hashlib.sha256(data).hexdigest()

            def extract(_original, _source, destination):
                destination.write_bytes(data)

            with patch.object(stapi_image, "FILES", {"table": ("DvbcChannelTable.lst", digest)}), \
                    patch.object(stapi_image.bootstrap, "extract", side_effect=extract):
                stapi_image.install(path / "firmware", root, bridge)
            runtime = root / "usr/local/lib/vbox-tv"
            state = root / "var/lib/vbox-tv"
            self.assertEqual((state / "services.jsonl").read_bytes(), b"")
            self.assertFalse((state / "first-scan.complete").exists())
            self.assertTrue((runtime / "start").stat().st_mode & 0o111)
            self.assertTrue((runtime / "tls.cnf").is_file())
            self.assertIn("OPENSSL_CONF=/usr/local/lib/vbox-tv/tls.cnf",
                          (runtime / "start").read_text())
            self.assertTrue((runtime / "gateway/browser_ts.py").is_file())
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
            self.assertFalse((state / "gateway.pem").exists())
            for name in ("web/login.html", "web/login.js", "web/player.js", "gateway/__main__.py",
                         "gateway/server.py", "gateway/auth.py", "gateway/scan.py", "gateway/tuner.py",
                         "gateway/live.py"):
                self.assertTrue((runtime / name).is_file(), name)
            self.assertTrue((runtime / "web/mpegts.min.js").is_file())
            self.assertTrue((runtime / "web/mpegts.LICENSE").is_file())
            self.assertEqual((runtime / "web/avplayer").exists(),
                             (stapi_image.TOOLS / "web/avplayer").exists())
            self.assertEqual('/avplayer/avplayer.js' in (runtime / "web/index.html").read_text(),
                             (runtime / "web/avplayer/avplayer.js").is_file())
            self.assertIn("::respawn:/usr/local/lib/vbox-tv/start",
                          (root / "etc/inittab").read_text())


if __name__ == "__main__":
    unittest.main()
