#!/usr/bin/env python3
"""Extract the validated, known VJ.2.66 and VJ.2.66.20 vendor update components."""
import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

ORIGINAL_SHA256 = "6c6f9dfa9f63112e82bfa584555dcfa7e70163e03cb5b24693ae6c30ac624452"
VJ26620_SHA256 = "7800b616b8bc1b5b2a86eca9036e7cf076d3cd799ce1cb603e0521700f8cf9bd"
HEADER = struct.Struct(">7I4B32s")
RAMFS_BYTES = 150 * 1024 * 1024
RAMFS_PARTITION_BYTES = 0x02C00000


def unpack_image(data):
    if len(data) < HEADER.size:
        raise ValueError("truncated uImage header")
    fields = HEADER.unpack_from(data)
    if fields[0] != 0x27051956 or len(data) != 64 + fields[3]:
        raise ValueError("uImage magic/length mismatch")
    header = bytearray(data[:64])
    header[4:8] = bytes(4)
    if zlib.crc32(header) != fields[1] or zlib.crc32(data[64:]) != fields[6]:
        raise ValueError("uImage CRC mismatch")
    return fields, data[64:]


def replace_payload(image, payload):
    fields, _ = unpack_image(image)
    fields = list(fields)
    fields[1], fields[3], fields[6] = 0, len(payload), zlib.crc32(payload)
    fields[1] = zlib.crc32(HEADER.pack(*fields))
    return HEADER.pack(*fields) + payload


def split_multi(image):
    fields, payload = unpack_image(image)
    if fields[9] != 4:
        raise ValueError("expected multi-image")
    lengths, pos = [], 0
    while True:
        if pos + 4 > len(payload):
            raise ValueError("unterminated multi-image length table")
        size = struct.unpack_from(">I", payload, pos)[0]
        pos += 4
        if size == 0:
            break
        lengths.append(size)
    parts = []
    for index, size in enumerate(lengths):
        part = payload[pos:pos + size]
        unpack_image(part)
        parts.append(part)
        pos += size
        if index < len(lengths) - 1:
            padding = (-size) % 4
            if payload[pos:pos + padding] != bytes(padding):
                raise ValueError("unexpected component alignment bytes")
            pos += padding
    if pos != len(payload):
        raise ValueError("unexpected trailing multi-image bytes")
    return parts



def extract(update, output):
    data = Path(update).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest not in (ORIGINAL_SHA256, VJ26620_SHA256):
        raise ValueError("unsupported update image; expected a verified VJ.2.66 or VJ.2.66.20 full update")
    parts = split_multi(data)
    if len(parts) != 6 or [unpack_image(p)[0][9] for p in parts] != [5, 2, 3, 2, 3, 6]:
        raise ValueError("unexpected firmware component layout")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    names = ("kernel.img", "rootfs.img", "script.img")
    selected = (parts[3], parts[4], parts[5])
    for name, image in zip(names, selected):
        (output / name).write_bytes(image)
    metadata = {"update_sha256": digest, "components": {
        name: {"bytes": len(image), "sha256": hashlib.sha256(image).hexdigest()}
        for name, image in zip(names, selected)}}
    (output / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("update", help="full VJ.2.66 or VJ.2.66.20 vendor update")
    parser.add_argument("output", help="output directory")
    args = parser.parse_args()
    print(json.dumps(extract(args.update, args.output), indent=2))


if __name__ == "__main__":
    main()
