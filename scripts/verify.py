#!/usr/bin/env python3
"""Verify a generated USB image against its build artifacts."""
import argparse
import hashlib
import struct
from pathlib import Path
from uuid import UUID

import usb
from firmware import unpack_image


def verify(directory):
    directory = Path(directory)
    kernel = (directory / "extracted/kernel.img").read_bytes()
    boot = usb.boot_image(directory)
    root = boot.read_bytes()
    debian = directory / "rootfs-debian.ext2"
    sectors = usb.debian_sectors(debian) if boot.name == "rootfs-bootstrap.img" else 0
    marker_path = directory / "file-root.txt"
    marker = marker_path.read_bytes() if marker_path.exists() else None
    folder = usb.file_name(marker) if marker is not None else "MAINSSH"
    volume_size, fat_size = usb.file_geometry(sectors) if marker else (usb.TOTAL, usb.FAT)
    usb.validate(kernel, 2)
    usb.validate(root, 3)
    expected = {b"SCRIPT~1IMG": usb.make_script(kernel, root, folder),
                b"KERNEL  IMG": kernel, b"ROOTFS  IMG": root}
    if marker:
        with debian.open("rb") as source:
            source.seek(1024 + 104)
            if source.read(16) != UUID(marker.decode().strip()).bytes:
                raise ValueError("file marker does not match root UUID")
        expected[b"ID      TXT"] = marker
        if (directory / "candidate.img").read_bytes() != expected[b"SCRIPT~1IMG"]:
            raise ValueError("wrong candidate script")
    path = directory / "vbox-usb.img"
    with path.open("rb") as f:
        mbr = f.read(512)
        if len(mbr) != 512 or mbr[510:] != b"\x55\xaa" or mbr[450] != 0x0B:
            raise ValueError("invalid MBR")
        start, total = struct.unpack_from("<II", mbr, 454)
        if (start, total) != (usb.START, volume_size) or any(mbr[478:510]):
            raise ValueError("unexpected partition geometry")
        end = start + total
        if sectors and not marker:
            second, count = struct.unpack_from("<II", mbr, 470)
            if (mbr[466] != 0x83 or second != usb.DEBIAN_START or second < end or
                    count != sectors or second % 2048):
                raise ValueError("invalid Debian partition geometry")
            end = second + count
        elif any(mbr[462:478]):
            raise ValueError("unexpected second partition")
        if path.stat().st_size != end * usb.SECTOR:
            raise ValueError("wrong disk size")
        f.seek(start * 512)
        bpb = f.read(512)
        if (struct.unpack_from("<H", bpb, 11)[0], bpb[13],
                struct.unpack_from("<H", bpb, 14)[0], bpb[16],
                struct.unpack_from("<I", bpb, 36)[0]) != (512, usb.SPC, usb.RESERVED, 2, fat_size):
            raise ValueError("unexpected FAT32 geometry")
        if struct.unpack_from("<II", bpb, 28) != (start, total):
            raise ValueError("FAT32 geometry does not match partition")
        f.seek((start + usb.RESERVED) * 512)
        fat = f.read(fat_size * 512)
        if fat != f.read(fat_size * 512):
            raise ValueError("FAT copies differ")
        base = (start + usb.RESERVED + 2 * fat_size) * 512

        def read_cluster(cluster):
            if cluster < 2 or cluster * 4 >= len(fat):
                raise ValueError("FAT cluster outside bounds")
            offset = base + (cluster - 2) * usb.CLUSTER
            if offset + usb.CLUSTER > (start + total) * usb.SECTOR:
                raise ValueError("cluster outside FAT32 partition")
            f.seek(offset)
            data = f.read(usb.CLUSTER)
            if len(data) != usb.CLUSTER:
                raise ValueError("short disk read")
            return data

        def entries(cluster):
            data = read_cluster(cluster)
            return {data[i:i + 11]: data[i:i + 32] for i in range(0, len(data), 32)
                    if data[i] not in (0, 0xE5) and data[i + 11] != 15}

        def read_file(ent):
            size = struct.unpack_from("<I", ent, 28)[0]
            if size != len(expected[ent[:11]]):
                raise ValueError("unexpected boot file size")
            cluster = struct.unpack_from("<H", ent, 26)[0] | struct.unpack_from("<H", ent, 20)[0] << 16
            data, seen = bytearray(), set()
            while cluster < 0x0FFFFFF8:
                if cluster in seen or len(data) >= size:
                    raise ValueError("invalid FAT chain")
                seen.add(cluster)
                data.extend(read_cluster(cluster))
                cluster = struct.unpack_from("<I", fat, cluster * 4)[0] & 0x0FFFFFFF
            if len(data) < size:
                raise ValueError("truncated file")
            return bytes(data[:size])

        root_entries = entries(2)
        script = read_file(root_entries[b"SCRIPT~1IMG"])
        _, payload = unpack_image(script)
        if struct.unpack_from(">II", payload) != (len(payload) - 8, 0):
            raise ValueError("invalid script payload")
        directory_cluster = struct.unpack_from("<H", root_entries[folder.encode().ljust(11)], 26)[0]
        files = entries(directory_cluster)
        contents = {b"SCRIPT~1IMG": script,
                    b"KERNEL  IMG": read_file(files[b"KERNEL  IMG"]),
                    b"ROOTFS  IMG": read_file(files[b"ROOTFS  IMG"])}
        if marker:
            contents[b"ID      TXT"] = read_file(files[b"ID      TXT"])
        for name, data in contents.items():
            if data != expected[name]:
                raise ValueError(f"{name!r} does not match build artifacts")
            print(f"{name.decode()}: {len(data)} bytes sha256={hashlib.sha256(data).hexdigest()}")
        if sectors:
            if marker:
                ent = files[b"ROOT    EXT"]
                size = struct.unpack_from("<I", ent, 28)[0]
                first = struct.unpack_from("<H", ent, 26)[0] | struct.unpack_from("<H", ent, 20)[0] << 16
                count = (size + usb.CLUSTER - 1) // usb.CLUSTER
                position = base + (first - 2) * usb.CLUSTER
                if (size != sectors * usb.SECTOR or first < 4 or
                        position + count * usb.CLUSTER > end * usb.SECTOR):
                    raise ValueError("invalid FAT root image extent")
                # The generated test fixture assigns a contiguous chain to ROOT.EXT.
                for cluster in range(first, first + count):
                    link = struct.unpack_from("<I", fat, cluster * 4)[0]
                    if link != (cluster + 1 if cluster + 1 < first + count else usb.EOC):
                        raise ValueError("unexpected root FAT chain")
                f.seek(position)
            else:
                f.seek(usb.DEBIAN_START * usb.SECTOR)
            with debian.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    if f.read(len(chunk)) != chunk:
                        raise ValueError("Debian partition does not match build artifact")
                if source.tell() != sectors * usb.SECTOR:
                    raise ValueError("Debian partition changed size during verification")
            print(f"{debian.name}: {sectors * usb.SECTOR} bytes verified")
    print("USB image content verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="build directory")
    args = parser.parse_args()
    verify(args.directory)
    directory = Path(args.directory)
    if (directory / "rootfs-bootstrap.img").is_file():
        import gzip
        import debian
        _, compressed = unpack_image((directory / "rootfs-bootstrap.img").read_bytes())
        if gzip.decompress(compressed) != (directory / "rootfs-bootstrap.ext2").read_bytes():
            raise ValueError("bootstrap image does not match ramdisk")
        debian.verify_pair(directory)
