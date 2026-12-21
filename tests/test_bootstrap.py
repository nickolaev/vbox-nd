import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import bootstrap

check_capacity = runpy.run_path(str(REPO / "tools/system/debian-smoke.py"))["check_capacity"]


class BootstrapTests(unittest.TestCase):
    def test_guest_script_syntax(self):
        for shell, name in (("sh", "bootstrap-init"), ("bash", "load-vbox-modules"),
                            ("sh", "file-init"), ("sh", "file-shutdown"), ("sh", "vbox-stop")):
            subprocess.run([shell, "-n", bootstrap.TOOLS / name], check=True)

    def test_bad_uuid_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "bootstrap.ext2"
            with self.assertRaises(ValueError):
                bootstrap.build(None, image, "not-a-uuid", None, None)
            self.assertFalse(image.exists())

    def test_modules_preserve_layout_and_require_matching_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def extract(original, source, target, mode=0o644):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"vermagic=" + original + b" preempt")
                target.chmod(mode)

            with patch.object(bootstrap, "extract", extract):
                bootstrap.install_modules(bootstrap.RELEASE.encode(), root)
                self.assertEqual(len(list(root.rglob("*.ko"))), 16)
                self.assertTrue((root / "root/modules/load_modules.sh").is_file())
                self.assertTrue((root / "usr/lib/firmware/cimax+_usbdvb.bin").is_file())
                (root / "other").mkdir()
                with self.assertRaisesRegex(ValueError, "wrong stock module release"):
                    bootstrap.install_modules(b"incorrect", root / "other")

    def test_smoke_checks_both_partition_and_filesystem_growth(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "disk"
            data = bytearray(16384)
            struct.pack_into("<II", data, 470, 8, 24)
            offset = 4096 + 1024
            data[offset + 56:offset + 58] = b"\x53\xef"
            struct.pack_into("<I16xI", data, offset + 4, 3, 2)
            disk.write_bytes(data)
            check_capacity(disk, len(data))
            with self.assertRaisesRegex(RuntimeError, "partition end"):
                check_capacity(disk, len(data) + 4096)
            data[offset + 4] = 2
            disk.write_bytes(data)
            with self.assertRaisesRegex(RuntimeError, "filesystem"):
                check_capacity(disk, len(data))
