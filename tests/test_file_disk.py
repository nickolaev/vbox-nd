"""Verify the synthetic FAT volume without mounting it or allocating a full rootfs."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

from test_images import image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import firmware
import usb
import verify


class FileDisk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.disk = self.out / "vbox-usb.img"
        self.root = self.out / "rootfs-debian.ext2"
        self.kernel = image(2, b"kernel")
        self.boot = image(3, b"bootstrap")
        self.marker = b"f2a0d05c-51f3-4f82-b536-ac87f599f15d\n"
        self.name = "DF2A0D05"
        (self.out / "extracted").mkdir()
        (self.out / "extracted/kernel.img").write_bytes(self.kernel)
        (self.out / "rootfs-bootstrap.img").write_bytes(self.boot)
        (self.out / "file-root.txt").write_bytes(self.marker)
        with self.root.open("wb") as file:
            file.seek(1128)
            file.write(UUID(self.marker.decode().strip()).bytes)
            file.seek(3 * 1024 * 1024 - 3)
            file.write(b"end")

    def build(self):
        usb.build_file(self.kernel, self.boot, self.disk, self.root, self.name, self.marker)

    def test_file_backed(self):
        self.build()
        verify.verify(self.out)
        candidate = (self.out / "candidate.img").read_bytes()
        _, payload = firmware.unpack_image(candidate)
        self.assertIn(b"/DF2A0D05/KERNEL.IMG", payload)
        self.assertIn(b"/DF2A0D05/ROOTFS.IMG", payload)
        self.assertIn(b"vbox.boot=DEBFILE", payload)
        self.assertIn(b"vbox.boot=NAND", payload)
        with self.disk.open("r+b") as f:
            mbr = f.read(512)
            self.assertEqual(mbr[462:510], bytes(48))
            f.seek(usb.START * usb.SECTOR + 36)
            fat_size = struct.unpack("<I", f.read(4))[0]
            base = (usb.START + usb.RESERVED + 2 * fat_size) * usb.SECTOR
            f.seek(base + usb.CLUSTER + 5 * 32)
            ent = f.read(32)
            self.assertEqual(ent[:11], b"ROOT    EXT")
            first = struct.unpack_from("<H", ent, 26)[0]
            f.seek(base + (first - 2) * usb.CLUSTER + self.root.stat().st_size - 3)
            self.assertEqual(f.read(3), b"end")
            f.seek(-1, 1)
            f.write(b"x")
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify.verify(self.out)

    def test_reject_invalid_identity_and_fat_limits(self):
        for value in (self.marker.upper(), self.marker.strip(), b"", b"../X"):
            with self.assertRaises(ValueError):
                usb.file_name(value)
        with self.assertRaises(ValueError):
            usb.build_file(self.kernel, self.boot, self.disk, self.root, "D0000000", self.marker)
        with self.assertRaises(ValueError):
            usb.file_geometry(2**32 // 512)
        with self.assertRaises(ValueError):
            usb.make_script(self.kernel, self.boot, "D; echo 1")
        self.assertFalse(self.disk.exists())
