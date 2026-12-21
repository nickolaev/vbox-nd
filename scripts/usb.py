#!/usr/bin/env python3
"""Build a sparse, partitioned USB disk with FAT32 boot files and an optional Debian partition."""
import argparse
import re
import struct
import zlib
from pathlib import Path
from uuid import UUID

SECTOR, START, TOTAL, FAT, RESERVED, SPC = 512, 2048, 2100000, 520, 32, 32
DEBIAN_START = ((START + TOTAL + 2047) // 2048) * 2048
CLUSTER = SECTOR * SPC
EOC = 0x0FFFFFFF
HEADER = struct.Struct(">7I4B32s")


def validate(data, kind):
    if len(data) < 64:
        raise ValueError("truncated uImage")
    fields = HEADER.unpack_from(data)
    h = bytearray(data[:64])
    h[4:8] = bytes(4)
    if (fields[0] != 0x27051956 or fields[9] != kind or
        fields[3] != len(data)-64 or zlib.crc32(h) != fields[1] or
        zlib.crc32(data[64:]) != fields[6]):
        raise ValueError("invalid uImage")


def entry(name, attr, cluster, size):
    b = bytearray(32)
    b[:11] = name
    b[11] = attr
    struct.pack_into("<H", b, 20, cluster >> 16)
    struct.pack_into("<H", b, 26, cluster & 65535)
    struct.pack_into("<I", b, 28, size)
    return b


def long_entries(name, alias):
    checksum = 0
    for byte in alias:
        checksum = (((checksum & 1) << 7) + (checksum >> 1) + byte) & 255
    data = name.encode("utf-16le") + b"\x00\x00"
    data += b"\xff" * (-len(data) % 26)
    for end in range(len(data), 0, -26):
        part = data[end-26:end]
        yield struct.pack("<B10sBBB12sH4s", end//26 | (0x40 if end == len(data) else 0),
                          part[:10], 15, 0, checksum, part[10:22], 0, part[22:])


def file_name(marker):
    value = str(UUID(marker.decode("ascii").strip()))
    if marker != (value + "\n").encode():
        raise ValueError("invalid file root ID")
    return "D" + value[:7].upper()


def file_geometry(sectors):
    if not 0 < sectors * SECTOR < 2**32:
        raise ValueError("root image exceeds FAT32 file size")
    # Keep the same free space as the stock fixture after the extra file.
    extra = (sectors + SPC - 1) // SPC
    overhead = (extra * 4 + SECTOR - 1) // SECTOR
    return TOTAL + extra * SPC + 2 * overhead, FAT + overhead


def make_script(kernel, root, folder="MAINSSH"):
    template = (Path(__file__).parent / "boot.cmd").read_text()
    if folder != "MAINSSH":
        if not re.fullmatch("D[0-9A-F]{7}", folder):
            raise ValueError("unsafe trial path")
        template = template.replace("/MAINSSH/", f"/{folder}/").replace(
            "vbox.boot=MAINSSH", "vbox.boot=DEBFILE")
    for name, image in (("KERNEL", kernel), ("ROOT", root)):
        for suffix, value in (("SIZE", len(image)), ("LIMIT", len(image) + 1),
                              ("CRC", zlib.crc32(image))):
            token = f"@{name}_{suffix}@"
            if template.count(token) != (3 if suffix == "SIZE" else 1):
                raise ValueError(f"unexpected script template token {token}")
            template = template.replace(token, f"{value:x}" if suffix != "CRC" else f"{value:08x}")
    script = b" ".join(line.strip().encode() for line in template.splitlines()) + b"\n"
    payload = struct.pack(">II", len(script), 0) + script
    fields = [0x27051956, 0, 0, len(payload), 0, 0, zlib.crc32(payload),
              5, 9, 6, 0, b"USB boot script"]
    fields[1] = zlib.crc32(HEADER.pack(*fields))
    return HEADER.pack(*fields) + payload


def boot_image(directory):
    bootstrap = directory / "rootfs-bootstrap.img"
    return bootstrap if bootstrap.is_file() else directory / "rootfs-ssh.img"


def debian_sectors(path):
    size = path.stat().st_size
    if not path.is_file() or not size or size % SECTOR or DEBIAN_START + size // SECTOR > 2**32:
        raise ValueError("invalid Debian partition size")
    return size // SECTOR


def build_file(kernel, root, output, debian, name, marker):
    if name != file_name(marker):
        raise ValueError("trial path does not match marker")
    build(kernel, root, output, debian, marker=marker)


def build(kernel, root, output, debian=None, *, marker=None):
    validate(kernel, 2)
    validate(root, 3)
    if len(kernel) >= 0x3ffffc or len(root) >= 0x2c00000:
        raise ValueError("image exceeds validated boot staging bounds")
    folder = file_name(marker) if marker else "MAINSSH"
    sectors = debian_sectors(debian) if debian is not None else 0
    total, fat = file_geometry(sectors) if marker else (TOTAL, FAT)
    script = make_script(kernel, root, folder)
    table = bytearray(fat * SECTOR)
    for i, v in enumerate((0x0ffffff8, EOC, EOC, EOC)):
        struct.pack_into("<I", table, 4*i, v)
    nextcluster = 4
    files = []
    items = [(b"SCRIPT~1IMG", script), (b"KERNEL  IMG", kernel), (b"ROOTFS  IMG", root)]
    if marker:
        items.extend([(b"ID      TXT", marker), (b"ROOT    EXT", None)])
    for name, data in items:
        size = len(data) if data is not None else sectors * SECTOR
        count = (size + CLUSTER - 1)//CLUSTER
        start = nextcluster
        nextcluster += count
        if nextcluster * 4 > len(table):
            raise ValueError("FAT capacity exceeded")
        for c in range(start, nextcluster):
            struct.pack_into("<I", table, c*4, c+1 if c+1 < nextcluster else EOC)
        files.append((name, data, start, size))
    free_clusters = (total - RESERVED - 2 * fat) // SPC - (nextcluster - 2)
    if free_clusters < 0:
        raise ValueError("files exceed FAT partition")
    with output.open("xb") as f:
        f.truncate((DEBIAN_START + sectors if sectors and not marker else START + total) * SECTOR)
        mbr = bytearray(SECTOR); mbr[510:] = b"\x55\xaa"; mbr[450] = 0x0b
        struct.pack_into("<II", mbr, 454, START, total)
        if sectors and not marker:
            mbr[466] = 0x83
            struct.pack_into("<II", mbr, 470, DEBIAN_START, sectors)
        f.write(mbr)
        boot = bytearray(SECTOR); boot[:11] = b"\xeb\x58\x90MSDOS5.0"
        struct.pack_into("<HBHBHHBHHHII", boot, 11, 512, SPC, RESERVED, 2, 0, 0, 0xf8, 0, 32, 64, START, total)
        struct.pack_into("<IHHIHH", boot, 36, fat, 0, 0, 2, 1, 6)
        boot[64:67] = b"\x80\x00\x29"; struct.pack_into("<I", boot, 67, 0x12345678)
        boot[71:90] = b"VBOX USB   FAT32   "; boot[510:] = b"\x55\xaa"
        info = bytearray(512); info[:4] = b"RRaA"; struct.pack_into("<4sII", info, 484, b"rrAa", 0xffffffff, 0xffffffff); info[510:] = b"\x55\xaa"
        if marker:
            struct.pack_into("<II", info, 488, free_clusters, nextcluster)
        for sector in (START, START+6):
            f.seek(sector*512); f.write(boot); f.write(info)
        f.seek((START+RESERVED)*512); f.write(table); f.write(table)
        base = (START+RESERVED+2*fat)*512
        offset = lambda c: base+(c-2)*CLUSTER
        f.seek(offset(2)); f.write(entry(folder.encode().ljust(11), 0x10, 3, 0))
        f.writelines(long_entries("script-mainssh_VJ.2.66.img", files[0][0]))
        f.write(entry(files[0][0], 0x20, files[0][2], len(script)))
        f.seek(offset(3)); f.write(entry(b".          ", 0x10, 3, 0)); f.write(entry(b"..         ", 0x10, 0 if marker else 2, 0))
        for name, _, cluster, size in files[1:]:
            f.write(entry(name, 0x20, cluster, size))
        for _, data, cluster, _ in files:
            if data is not None:
                f.seek(offset(cluster)); f.write(data)
        if sectors:
            f.seek(offset(files[-1][2]) if marker else DEBIAN_START * SECTOR)
            with debian.open("rb") as source:
                zero = bytes(1024 * 1024)
                while chunk := source.read(len(zero)):
                    if chunk == zero:
                        f.seek(len(chunk), 1)
                    else:
                        f.write(chunk)
                if source.tell() != sectors * SECTOR:
                    raise ValueError("Debian partition changed size during copy")
    if marker:
        with (output.parent / "candidate.img").open("xb") as candidate:
            candidate.write(script)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kernel", required=True, type=Path)
    p.add_argument("--rootfs", required=True, type=Path)
    p.add_argument("--debian", type=Path, help="persistent Debian ext2 image")
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args()
    build(a.kernel.read_bytes(), a.rootfs.read_bytes(), a.output, a.debian)
