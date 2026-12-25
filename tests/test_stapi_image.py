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
    def test_manifests_match_firmware_file_hashes(self):
        for manifest, files in (("stock.sha256", stapi_image.FILES),
                                ("stock-vj26620.sha256", stapi_image.FILES_V26620)):
            expected = {
                name if name != "DvbcChannelTable.lst" else "/home/httpd/pub/" + name: digest
                for name, digest in files.values()
            }
            actual = {
                path: digest for digest, path in
                (line.split() for line in (stapi_image.TOOLS / manifest).read_text().splitlines())
            }
            self.assertEqual(actual, expected)

    def test_tuner_install_requires_one_coherent_release(self):
        payloads = [{source: (source + version).encode()
                     for source in stapi_image.FILES}
                    for version in ("old", "new")]
        for source in ("lib/libmme.so", "home/httpd/dvbcChnlsList/DvbcChannelTable.lst"):
            payloads[1][source] = payloads[0][source]
        def profile(payload):
            return {source: (name, hashlib.sha256(payload[source]).hexdigest())
                    for source, (name, _) in stapi_image.FILES.items()}

        mixed = {**payloads[0], "lib/libics.so": payloads[1]["lib/libics.so"]}
        unknown = {**payloads[0], "lib/libics.so": b"unknown"}
        for label, payload, valid in (("old", payloads[0], True),
                                      ("new", payloads[1], True),
                                      ("stale", payloads[1], False),
                                      ("mixed", mixed, False),
                                      ("unknown", unknown, False)):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as name:
                path = Path(name)
                root = path / "root"
                (root / "etc").mkdir(parents=True)
                (root / "etc/inittab").write_text("")
                bridge = path / "bridge"
                bridge.write_bytes(b"test bridge" +
                                   (stapi_image.BRIDGE_ABIS if label == "new" else b""))

                def extract(_original, source, destination):
                    destination.write_bytes(payload[source])

                with patch.object(stapi_image, "FILES", profile(payloads[0])), \
                        patch.object(stapi_image, "FILES_V26620", profile(payloads[1])), \
                        patch.object(stapi_image.bootstrap, "extract", side_effect=extract):
                    if valid:
                        stapi_image.install(path / "firmware", root, bridge)
                        runtime = root / "usr/local/lib/vbox-tv"
                        self.assertTrue((runtime / "stock-vj26620.sha256").is_file())
                        self.assertTrue((runtime / "stock.sha256").is_file())
                    else:
                        message = ("rebuilt dual-version bridge" if label == "stale"
                                   else "mixed firmware tuner files")
                        with self.assertRaisesRegex(ValueError, message):
                            stapi_image.install(path / "firmware", root, bridge)
                        self.assertFalse((root / "usr/local/lib/vbox-tv/bridge").exists())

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
            for name in ("web/login.html", "web/login.js", "web/player.js", "web/fast-player.js", "web/ts-demux.js", "web/mp2.js", "gateway/__main__.py",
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
