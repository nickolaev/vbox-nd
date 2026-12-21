#!/usr/bin/env python3
"""Boot a snapshot and verify that the generated filesystem runs its shell."""
import os
import selectors
import subprocess
import sys
import time

MARKER = b"VBOX_ND_R2D_SHELL_OK"
INIT = b"Run /bin/sh as init process"
PANIC = b"Kernel panic - not syncing:"
SETTLE_SECONDS = 2


def run(kernel, rootfs):
    cmd = [os.path.join(os.path.dirname(__file__), "boot.sh"), kernel, rootfs, "--smoke"]
    process = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, bufsize=0,
    )
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + 180
    buffer = bytearray()
    passed_at = None
    try:
        while time.monotonic() < deadline:
            for key, _ in selector.select(timeout=0.25):
                data = os.read(key.fd, 4096)
                if not data:
                    raise RuntimeError(f"QEMU exited early ({process.poll()})")
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
                buffer.extend(data)
                if PANIC in buffer:
                    raise RuntimeError("guest kernel panic")
                init_at = buffer.find(INIT)
                if passed_at is None and init_at >= 0 and MARKER in buffer[init_at + len(INIT):]:
                    passed_at = time.monotonic()
            if passed_at is not None and time.monotonic() - passed_at >= SETTLE_SECONDS:
                print("\nPASS r2d kernel and root filesystem shell")
                return
        raise RuntimeError("timeout waiting for root filesystem shell marker")
    finally:
        selector.close()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: smoke.py KERNEL_ZIMAGE ROOTFS_EXT2")
    run(*sys.argv[1:])
