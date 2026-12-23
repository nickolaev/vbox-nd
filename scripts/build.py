#!/usr/bin/env python3
"""Build a USB boot image from the supported VBox firmware."""
import argparse
import gzip
from pathlib import Path

import usb
from firmware import extract, replace_payload, unpack_image, VJ26620_SHA256
from rootfs import patch


def build(update, output, rootfs="stock", hostname="vbox", size="2G", cache=None, grow=None):
    file_root = rootfs == "debian-file"
    if grow is None:
        grow = not file_root
    if rootfs not in ("stock", "debian", "debian-file"):
        raise ValueError("unknown rootfs profile")
    if rootfs != "stock":
        import debian
        if file_root and grow:
            raise ValueError("file-backed Debian requires --grow no")
        amount = debian.options(hostname, size)
        if file_root:
            usb.file_geometry(amount // usb.SECTOR)
        required = ("rootfs.tar",) if file_root else ("rootfs.tar", "grow")
        if not cache or not all((cache / item).is_file() for item in required):
            raise ValueError("missing Debian cache, run make debian-setup")
    output = Path(output)
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    extracted = output / "extracted"
    metadata = extract(update, extracted)
    if metadata["update_sha256"] == VJ26620_SHA256:
        if rootfs != "debian" or not (cache / "tuner" / "bridge").is_file():
            raise ValueError("VJ.2.66.20 requires partitioned Debian with the tuner bundle")
        from stapi_image import require_v26620_bridge
        require_v26620_bridge(cache / "tuner" / "bridge")
    template = (extracted / "rootfs.img").read_bytes()
    _, compressed = unpack_image(template)
    root = gzip.decompress(compressed)
    if len(root) != 150 * 1024 * 1024 or root[1080:1082] != b"\x53\xef":
        raise ValueError("unexpected root filesystem geometry")
    raw = output / "rootfs-original.ext2"
    raw.write_bytes(root)
    persistent = None
    if rootfs != "stock":
        patched, persistent = debian.build(raw, output, cache, hostname, size, grow, file_root)
    else:
        patched = output / "rootfs-ssh.ext2"
        patch(raw, patched)
    filesystem = patched.read_bytes()
    result = replace_payload(template, gzip.compress(filesystem, compresslevel=9, mtime=0))
    if len(result) > 0x2c00000:
        raise ValueError("root filesystem exceeds supported boot staging size")
    root_image = patched.with_suffix(".img")
    root_image.write_bytes(result)
    kernel = (extracted / "kernel.img").read_bytes()
    disk = output / "vbox-usb.img"
    if file_root:
        marker = (output / "file-root.txt").read_bytes()
        usb.build_file(kernel, result, disk, persistent, usb.file_name(marker), marker)
    else:
        usb.build(kernel, result, disk, persistent)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("update", help="full VJ.2.66 or VJ.2.66.20 update")
    parser.add_argument("output", help="build directory")
    parser.add_argument("--rootfs", choices=("stock", "debian", "debian-file"), default="stock")
    parser.add_argument("--hostname", default="vbox")
    parser.add_argument("--size", default="2G")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--grow", choices=("yes", "no"))
    args = parser.parse_args()
    build(args.update, args.output, args.rootfs, args.hostname, args.size, args.cache,
          args.grow == "yes" if args.grow else None)
