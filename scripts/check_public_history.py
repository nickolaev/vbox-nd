#!/usr/bin/env python3
"""Screen reachable Git blobs for common excluded release artifacts.

This is not proof of licensing or absence of private data.
"""
import re
import subprocess
import sys


def forbidden_path(path):
    return (re.search(r"\.(?:ub|vbx|bin|rom|raw|elf|img|ext2|ko|so(?:\.[^/]*)?|wasm|bundle|ts|m3u)$", path, re.I)
            or path.rsplit("/", 1)[-1] in ("rootfs.tar", "rootfs.tar.tmp",
                                            "DvbcChannelTable.lst", "services.jsonl")
            or path.startswith("tools/stapi/web/avplayer/")
            or path in ("kernel/reference/stock-kernel.config",
                        "evidence/rea-stock-tuner-modules.json"))


def forbidden_content(data):
    if data.startswith((b"\x7fELF", b"\x00asm", b"\x27\x05\x19\x56")):
        return "ELF, WebAssembly or U-Boot image signature"
    if data[1080:1082] == b"\x53\xef":
        return "ext filesystem signature"
    return None


def main():
    output = subprocess.check_output(["git", "rev-list", "--objects", "--all"], text=True)
    paths = subprocess.check_output(["git", "log", "--all", "--pretty=format:",
                                     "--name-only", "--no-renames", "-m", "-z"]).decode(
                                         errors="surrogateescape").split("\0")
    objects = {}
    failed = False
    for path in sorted(set(paths)):
        if path and forbidden_path(path):
            print(f"Forbidden path: {path}", file=sys.stderr)
            failed = True
    for line in output.splitlines():
        oid, _, path = line.partition(" ")
        objects.setdefault(oid, path)
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        for oid, path in objects.items():
            proc.stdin.write((oid + "\n").encode())
            proc.stdin.flush()
            header = proc.stdout.readline().decode().strip().split()
            if len(header) != 3:
                raise RuntimeError(f"cannot inspect Git object {oid}")
            _, kind, size = header
            # Only the header is needed, even for an accidentally committed disk image.
            data = proc.stdout.read(min(int(size), 1082))
            remaining = int(size) - len(data)
            while remaining:
                chunk = proc.stdout.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise RuntimeError("truncated Git object")
                remaining -= len(chunk)
            if proc.stdout.read(1) != b"\n":
                raise RuntimeError("unexpected Git batch framing")
            issue = forbidden_content(data) if kind == "blob" else None
            if issue:
                print(f"{issue}: {path or oid} ({oid})", file=sys.stderr)
                failed = True
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("git cat-file failed")
    if failed:
        return 1
    print(f"Screened {len(objects)} reachable objects; no common excluded artifacts found.")
    print("Manual privacy, source provenance and license review is still required.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
