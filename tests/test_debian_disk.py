"""Debian uses an aligned second partition after the unchanged boot volume."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from test_images import image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import usb
import verify


class DebianDisk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.disk = self.out / "vbox-usb.img"
        self.root = self.out / "rootfs-debian.ext2"
        self.kernel = image(2, b"kernel")
        self.boot = image(3, b"bootstrap")
        (self.out / "extracted").mkdir()
        (self.out / "extracted/kernel.img").write_bytes(self.kernel)
        (self.out / "rootfs-bootstrap.img").write_bytes(self.boot)
        with self.root.open("wb") as f:
            f.write(b"start")
            f.seek(3 * 1024 * 1024 - 3)
            f.write(b"end")

    def test_partition_and_contents(self):
        usb.build(self.kernel, self.boot, self.disk, debian=self.root)
        with self.disk.open("rb") as f:
            mbr = f.read(512)
            self.assertEqual(struct.unpack_from("<II", mbr, 454), (2048, 2100000))
            self.assertEqual(mbr[466], 0x83)
            start, count = struct.unpack_from("<II", mbr, 470)
            self.assertEqual((start, count), (2103296, 6144))
            self.assertEqual(self.disk.stat().st_size, (start + count) * 512)
            f.seek(start * 512)
            self.assertEqual(f.read(), self.root.read_bytes())
        verify.verify(self.out)
        for offset, damage in ((466, b"\x00"), (470, struct.pack("<I", 2048)),
                               (474, struct.pack("<I", count - 1)), (482, b"\x83"),
                               (start * 512 + 2000000, b"x")):
            with self.subTest(offset=offset), self.disk.open("r+b") as f:
                f.seek(offset)
                original = f.read(len(damage))
                f.seek(offset)
                f.write(damage)
                f.flush()
                with self.assertRaises(ValueError):
                    verify.verify(self.out)
                f.seek(offset)
                f.write(original)

    def test_reject_bad_size(self):
        for size in (0, 513, (2**32 - usb.DEBIAN_START + 1) * 512):
            with self.subTest(size=size):
                with self.root.open("wb") as f:
                    f.truncate(size)
                with self.assertRaises(ValueError):
                    usb.build(self.kernel, self.boot, self.disk, debian=self.root)
                self.assertFalse(self.disk.exists())
