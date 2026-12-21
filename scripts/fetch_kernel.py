#!/usr/bin/env python3
"""Download the pinned R2D test kernel used by upstream QEMU tests."""
import hashlib
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

URL = "https://storage.tuxboot.com/20230331/sh4/zImage"
SHA256 = "29d9b2aba604a0f53a5dc3b5d0f2b8e35d497de1129f8ee5139eb6fdf0db692f"


def fetch(target):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            temp_name = out.name
            digest = hashlib.sha256()
            with urllib.request.urlopen(URL, timeout=60) as source:
                while data := source.read(1024 * 1024):
                    out.write(data)
                    digest.update(data)
        if digest.hexdigest() != SHA256:
            raise ValueError("SH4 test kernel SHA-256 mismatch")
        os.link(temp_name, target)
        print(f"Verified {target}")
    finally:
        if temp_name is not None:
            os.unlink(temp_name)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: fetch_kernel.py OUTPUT_PATH")
    fetch(sys.argv[1])
