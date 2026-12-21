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
                stapi_image.install(path / "firmware", root, bridge, "vbox")
            runtime = root / "home/admin/stapi-lab"
            self.assertEqual((runtime / "services.jsonl").read_bytes(), b"")
            self.assertFalse((runtime / "first-scan.complete").exists())
            self.assertTrue((runtime / "first-scan.sh").stat().st_mode & 0o111)
            self.assertTrue((runtime / "browser_ts.py").is_file())
            self.assertTrue((runtime / "web/mpegts.min.js").is_file())
            self.assertTrue((runtime / "web/mpegts.LICENSE").is_file())
            self.assertEqual((runtime / "web/avplayer").exists(),
                             (stapi_image.TOOLS / "web/avplayer").exists())
            self.assertEqual('/avplayer/avplayer.js' in (runtime / "web/index.html").read_text(),
                             (runtime / "web/avplayer/avplayer.js").is_file())
            self.assertIn("::once:/home/admin/stapi-lab/first-scan.sh",
                          (root / "etc/inittab").read_text())


if __name__ == "__main__":
    unittest.main()
