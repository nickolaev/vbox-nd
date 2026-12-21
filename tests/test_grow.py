"""Exercise the ramdisk grower on disposable files, never block devices."""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

START = 2103296
OLD = 32768
NEW = 65536
SOURCE = Path(__file__).resolve().parents[1] / "tools/debian/grow.c"


@unittest.skipUnless(shutil.which("cc") or os.getenv("SH_CC"), "requires a C compiler")
class Grow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        binary = Path(temp.name) / "grow"
        cross = os.getenv("SH_CC")
        cls.command = [shutil.which(os.environ["QEMU_SH4"]), binary] if cross else [binary]
        subprocess.run([cross or "cc", "-O0", "-Wall", "-Wextra", "-Werror",
                        *(["-static", "-no-pie"] if cross else []),
                        "-DGROW_FILE_TEST", SOURCE, "-o", binary], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.disk = self.path / "disk"
        self.root = self.path / "partition"
        self.uuid = uuid.uuid4()
        self.mbr = bytearray(512)
        self.mbr[510:] = b"\x55\xaa"
        struct.pack_into("<B3xII", self.mbr, 450, 11, 2048, 2100000)
        struct.pack_into("<B3xII", self.mbr, 466, 131, START, OLD)
        with self.disk.open("wb") as disk:
            disk.write(self.mbr)
            disk.truncate((START + NEW) * 512)
        with self.root.open("wb") as root:
            root.truncate(OLD * 512)
            root.seek(1028)
            root.write(struct.pack("<I", OLD // 2))
            root.seek(1080)
            root.write(b"\x53\xef")
            root.seek(1128)
            root.write(self.uuid.bytes)
        self.env = dict(os.environ, PATH=str(self.path))
        for tool in ("e2fsck", "resize2fs"):
            script = self.path / tool
            script.write_text(f'#!/bin/sh\nexit "${{{tool.upper()}_STATUS:-0}}"\n')
            script.chmod(0o755)

    def invoke(self, *args, success=True):
        result = subprocess.run([*self.command, *args, self.disk, self.root, str(self.uuid)],
                                check=False, env=self.env, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)

    def header(self):
        with self.disk.open("rb") as f:
            return f.read(512)

    def test_check_resize_and_retry(self):
        self.invoke("--check")
        self.assertEqual(self.header(), self.mbr)
        self.env["E2FSCK_STATUS"] = "4"
        self.invoke(success=False)
        self.assertEqual(self.header(), self.mbr)
        self.env.update(E2FSCK_STATUS="1", RESIZE2FS_STATUS="1")
        self.invoke(success=False)
        struct.pack_into("<I", self.mbr, 474, NEW)
        self.assertEqual(self.header(), self.mbr)
        self.assertEqual(self.root.stat().st_size, NEW * 512)
        self.invoke(success=False)
        self.env["RESIZE2FS_STATUS"] = "0"
        self.invoke()
        self.assertEqual(self.header(), self.mbr)

    def test_reject_unsafe_disk(self):
        for offset in (450, 454, 458, 466, 470, 474, 478, 494, 510):
            with self.subTest(offset=offset):
                bad = self.mbr.copy()
                bad[offset] ^= 1
                with self.disk.open("r+b") as f:
                    f.write(bad)
                self.invoke(success=False)
                self.assertEqual(self.header(), bad)

    def test_reject_wrong_root(self):
        self.uuid = uuid.uuid4()
        self.invoke(success=False)
        self.assertEqual(self.header(), self.mbr)

    @unittest.skipUnless(all(shutil.which(tool) for tool in ("mke2fs", "e2fsck", "resize2fs")),
                         "requires e2fsprogs")
    def test_real_ext2(self):
        self.env = os.environ.copy()
        subprocess.run(["mke2fs", "-q", "-F", "-t", "ext2", "-b", "4096",
                        "-U", str(self.uuid), self.root], check=True)
        self.invoke()
        self.invoke()
        subprocess.run(["e2fsck", "-fn", self.root], check=True, capture_output=True)
        with self.root.open("rb") as f:
            f.seek(1028)
            self.assertEqual(struct.unpack("<I", f.read(4))[0], NEW // 8)
