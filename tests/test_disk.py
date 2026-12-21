"""Read the produced disk as a FAT32 consumer would."""
import struct
import tempfile
import unittest
from pathlib import Path

from test_images import firmware, image, usb


class DiskImage(unittest.TestCase):
    def test_partition_and_files(self):
        kernel = image(2, b"k" * 20000)
        rootfs = image(3, b"r" * 40000)
        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "usb.img"
            usb.build(kernel, rootfs, disk)
            with disk.open("rb") as f:
                mbr = f.read(512)
                self.assertEqual(mbr[510:], b"\x55\xaa")
                self.assertEqual(mbr[450], 0x0B)
                start, sectors = struct.unpack_from("<II", mbr, 454)
                self.assertEqual((start, sectors), (usb.START, usb.TOTAL))
                f.seek(start * 512)
                bpb = f.read(512)
                self.assertEqual(struct.unpack_from("<H", bpb, 11)[0], 512)
                spc, reserved, fats = struct.unpack_from("<BHB", bpb, 13)
                fat_size = struct.unpack_from("<I", bpb, 36)[0]
                f.seek((start + reserved) * 512)
                table = f.read(fat_size * 512)
                self.assertEqual(f.read(fat_size * 512), table)
                data_start = (start + reserved + fats * fat_size) * 512
                cluster_size = spc * 512

                def cluster_data(c):
                    f.seek(data_start + (c - 2) * cluster_size)
                    return f.read(cluster_size)

                def entries(c):
                    data = cluster_data(c)
                    return [data[i:i + 32] for i in range(0, len(data), 32)
                            if data[i] not in (0, 0xE5) and data[i + 11] != 15]

                def read_file(ent):
                    cluster = struct.unpack_from("<H", ent, 26)[0] | (
                        struct.unpack_from("<H", ent, 20)[0] << 16)
                    size = struct.unpack_from("<I", ent, 28)[0]
                    result, seen = bytearray(), set()
                    while cluster < 0x0FFFFFF8:
                        self.assertNotIn(cluster, seen)
                        seen.add(cluster)
                        result.extend(cluster_data(cluster))
                        cluster = struct.unpack_from("<I", table, cluster * 4)[0] & 0x0FFFFFFF
                    return bytes(result[:size])

                root_entries = {e[:11]: e for e in entries(2)}
                script = read_file(root_entries[b"SCRIPT~1IMG"])
                fields, payload = firmware.unpack_image(script)
                self.assertEqual(fields[9], 6)
                length, terminator = struct.unpack_from(">II", payload)
                self.assertEqual((length, terminator), (len(payload) - 8, 0))
                self.assertIn(b"vbox.boot=MAINSSH", payload)
                directory = root_entries[b"MAINSSH    "]
                dir_cluster = struct.unpack_from("<H", directory, 26)[0]
                files = {e[:11]: e for e in entries(dir_cluster)}
                self.assertEqual(read_file(files[b"KERNEL  IMG"]), kernel)
                self.assertEqual(read_file(files[b"ROOTFS  IMG"]), rootfs)
            with self.assertRaises(FileExistsError):
                usb.build(kernel, rootfs, disk)
