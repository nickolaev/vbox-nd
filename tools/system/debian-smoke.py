#!/usr/bin/env python3
"""Exercise the USB root handoff and expansion in an isolated R2D guest."""
import gzip
import os
import selectors
import stat
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def initramfs(bootstrap, directory):
    # The R2D test kernel has no ram0. Repack the same programs into newc.
    tree = directory / "root"
    tree.mkdir()
    dump = subprocess.run(["debugfs", "-R", f"rdump / {tree}", bootstrap], check=True,
                          stderr=subprocess.PIPE, text=True)
    # rdump cannot chown as an unprivileged user. The newc writer sets uid/gid.
    for line in dump.stderr.splitlines():
        if "while changing ownership" not in line and not line.startswith("debugfs "):
            raise RuntimeError(line)
    # Only the disposable test disk receives the extra BusyBox init action.
    init = tree / "sbin/init"
    handoff = "cd /newroot"
    if init.read_text().count(handoff) != 1:
        raise RuntimeError("unexpected bootstrap handoff")
    init.write_text(init.read_text().replace(handoff, """
if [ ! -f /newroot/vbox-smoke ]; then
    /bin/busybox cp /smoke /newroot/vbox-smoke
    /bin/busybox cp /telnet-check.py /newroot/vbox-telnet-check.py
    echo '::sysinit:/bin/sh /vbox-smoke' >> /newroot/etc/inittab
fi
""" + handoff))
    (tree / "smoke").write_bytes(Path(__file__).with_name("debian-guest.sh").read_bytes())
    (tree / "telnet-check.py").write_bytes(Path(__file__).with_name("telnet-check.py").read_bytes())
    # pivot_root cannot detach the kernel's initial rootfs. Put the real
    # bootstrap on a separate tmpfs so its regular pivot_root path runs.
    (tree / "ram").mkdir()
    (tree / "init").write_text("""#!/bin/sh
set -eu
/bin/mount -t tmpfs tmpfs /ram
/bin/busybox cp -a /bin /dev /etc /lib /newroot /proc /run /sbin /sys /tmp /smoke /telnet-check.py /ram/
exec /bin/busybox switch_root /ram /sbin/init
""")
    (tree / "init").chmod(0o755)
    data = bytearray()

    def entry(name, mode, content=b"", major=0, minor=0):
        name = os.fsencode(name) + b"\0"
        data.extend(b"070701")
        for value in (len(data), mode, 0, 0, 1, 0, len(content), 0, 0, major, minor, len(name), 0):
            data.extend(f"{value:08x}".encode())
        data.extend(name)
        data.extend(bytes(-len(data) % 4))
        data.extend(content)
        data.extend(bytes(-len(data) % 4))

    for path in sorted(tree.rglob("*")):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            content = os.fsencode(os.readlink(path))
        elif stat.S_ISREG(mode):
            content = path.read_bytes()
        elif stat.S_ISDIR(mode):
            content = b""
        else:
            continue
        entry(path.relative_to(tree), mode, content)
    entry("dev/console", stat.S_IFCHR | 0o600, major=5, minor=1)
    entry("TRAILER!!!", 0)
    archive = directory / "initramfs.cpio"
    archive.write_bytes(data)
    return archive


def boot(kernel, archive, disk, marker, *, ramdisk=False, reject=False):
    args = "console=ttySC1,115200 noiotrap"
    if ramdisk:
        # The stock VBox kernel starts with a read-only RAM disk.
        args += " root=/dev/ram0 ramdisk_size=153600 ro"
    cmd = ["qemu-system-sh4", "-M", "r2d", "-cpu", "sh7785", "-m", "256",
           "-kernel", kernel, "-initrd", archive,
           "-drive", f"file={disk},if=ide,format=raw",
           "-append", args,
           "-nic", "none", "-nographic", "-monitor", "none",
           "-serial", "null", "-serial", "stdio", "-no-reboot"]
    start = time.monotonic()
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as guest, selectors.DefaultSelector() as selector:
        assert guest.stdout is not None
        selector.register(guest.stdout, selectors.EVENT_READ)
        output = bytearray()
        try:
            while time.monotonic() - start < 240:
                for key, _ in selector.select(0.5):
                    block = os.read(key.fd, 4096)
                    if not block:
                        raise RuntimeError("guest exited before Debian startup")
                    sys.stdout.buffer.write(block)
                    sys.stdout.buffer.flush()
                    output.extend(block)
                    if reject and marker in output and b"Debian bootstrap failed" in output:
                        return
                    if any(failure in output for failure in (b"Kernel panic", b"Debian bootstrap failed",
                                                              b"VBOX_SMOKE_FAILED", b"VBox file shutdown failed")):
                        raise RuntimeError("guest boot failed")
                    clean = not ramdisk or b"loop detached, FAT unmounted" in output
                    if not reject and marker in output and clean:
                        return
            raise RuntimeError("timed out waiting for Debian startup")
        finally:
            guest.terminate()
            try:
                guest.wait(timeout=5)
            except subprocess.TimeoutExpired:
                guest.kill()


def check_capacity(disk, expected):
    with disk.open("rb") as f:
        f.seek(470)
        start, count = struct.unpack("<II", f.read(8))
        if (start + count) * 512 != expected:
            raise RuntimeError("unexpected Debian partition end")
        f.seek(start * 512 + 1024)
        sb = f.read(128)
        blocks, shift = struct.unpack_from("<I16xI", sb, 4)
        if sb[56:58] != b"\x53\xef" or shift > 2 or blocks != count * 512 // (1024 << shift):
            raise RuntimeError("filesystem does not fill partition")


def run_file(kernel, image, directory):
    # Boot the actual legacy ramdisk. Modify only a disposable copy of the
    # Debian filesystem to add the test action. No host loop mounts needed.
    archive = directory / "ram.gz"
    archive.write_bytes((image / "rootfs-bootstrap.img").read_bytes()[64:])
    disk = directory / "disk"
    root = directory / "root.ext2"
    for src, dst in (("vbox-usb.img", disk), ("rootfs-debian.ext2", root)):
        subprocess.run(["cp", "--sparse=always", image / src, dst], check=True)

    def edit(command):
        return subprocess.check_output(["debugfs", "-w", "-R", command, root])

    inittab = directory / "inittab"
    inittab.write_bytes(edit("cat /etc/inittab") + b"::sysinit:/bin/sh /vbox-smoke\n")
    edit("rm /etc/inittab")
    edit(f"write {inittab} /etc/inittab")
    edit(f"write {Path(__file__).with_name('debian-guest.sh')} /vbox-smoke")
    edit(f"write {Path(__file__).with_name('telnet-check.py')} /vbox-telnet-check.py")
    subprocess.run(["e2fsck", "-fn", root], check=True)
    # usb.build_file uses contiguous clusters and stores the trial directory
    # at cluster 3. Locate the file from its FAT directory entry.
    with disk.open("r+b") as f:
        mbr = f.read(512)
        start = struct.unpack_from("<I", mbr, 454)[0]
        f.seek(start * 512)
        bpb = f.read(512)
        cluster = bpb[13] * 512
        base = (start + struct.unpack_from("<H", bpb, 14)[0] +
                bpb[16] * struct.unpack_from("<I", bpb, 36)[0]) * 512
        f.seek(base + cluster)
        files = f.read(cluster)
        index = files.index(b"ROOT    EXT")
        entry = base + cluster + index
        first = struct.unpack_from("<H", files, index + 26)[0] | struct.unpack_from("<H", files, index + 20)[0] << 16
        offset = base + (first - 2) * cluster
        if index % 32 or struct.unpack_from("<I", files, index + 28)[0] != root.stat().st_size:
            raise RuntimeError("unexpected ROOT.EXT entry")
        f.seek(offset)
        with root.open("rb") as source:
            zero = bytes(1024 * 1024)
            while chunk := source.read(len(zero)):
                if chunk == zero:
                    f.seek(len(chunk), 1)
                else:
                    f.write(chunk)

    for marker in (b"VBOX_DEBIAN_READY", b"VBOX_DEBIAN_PERSISTED"):
        boot(kernel, archive, disk, marker, ramdisk=True)
        with disk.open("rb") as f:
            if f.read(512) != mbr:
                raise RuntimeError("file boot changed partition table")
            f.seek(offset + 1024 + 58)
            if f.read(2) != b"\x01\x00":
                raise RuntimeError("loop filesystem was not cleanly unmounted")
    for pos, damage, reason in ((entry, b"X", b"Missing or incomplete ROOT.EXT"),
                                (entry + 28, struct.pack("<I", 4096), b"Missing or incomplete ROOT.EXT"),
                                (offset + 1128, bytes(16), b"Wrong ROOT.EXT identity")):
        with disk.open("r+b") as f:
            f.seek(pos)
            original = f.read(len(damage))
            f.seek(pos)
            f.write(damage)
        boot(kernel, archive, disk, reason, ramdisk=True, reject=True)
        with disk.open("r+b") as f:
            f.seek(pos)
            f.write(original)
    # Simulate another user of the same file before our loop allocation.
    ram = directory / "busy.ext2"
    ram.write_bytes(gzip.decompress(archive.read_bytes()))
    init = directory / "busy-init"
    source = subprocess.check_output(["debugfs", "-R", "cat /sbin/init", ram])
    hook = b"for dev in /dev/loop"
    if source.count(hook) != 1:
        raise RuntimeError("unexpected loop discovery code")
    init.write_bytes(source.replace(hook, b'losetup -r /dev/loop0 "$image"\n' + hook))
    init.chmod(0o755)
    for command in ("rm /sbin/init", f"write {init} /sbin/init"):
        subprocess.run(["debugfs", "-w", "-R", command, ram], check=True)
    archive.write_bytes(gzip.compress(ram.read_bytes()))
    boot(kernel, archive, disk, b"ROOT.EXT is already attached", ramdisk=True, reject=True)
    print("\nPASS file-backed Debian boot, persistence, shutdown and invalid root rejection")


def run(kernel, image):
    with tempfile.TemporaryDirectory(prefix="vbox-r2d-") as tmp:
        directory = Path(tmp)
        if (image / "file-root.txt").exists():
            run_file(kernel, image, directory)
            return
        archive = initramfs(image / "rootfs-bootstrap.ext2", directory)
        disk = directory / "usb.img"
        source = image / "vbox-usb.img"
        marker = subprocess.check_output(
            ["debugfs", "-R", "stat /etc/vbox-grow-root", image / "rootfs-debian.ext2"],
            stderr=subprocess.DEVNULL,
        )
        grow = b"Type: regular" in marker
        subprocess.run(["cp", "--sparse=always", source, disk], check=True)
        with disk.open("r+b") as target:
            target.truncate(source.stat().st_size + 128 * 1024 * 1024)
        expected = (disk if grow else source).stat().st_size
        boot(kernel, archive, disk, b"VBOX_DEBIAN_READY")
        check_capacity(disk, expected)
        # A second boot must retain the SSH key and compiled test executable.
        # Extra tail space also proves that the expansion marker was consumed.
        with disk.open("r+b") as target:
            target.truncate(disk.stat().st_size + 16 * 1024 * 1024)
        boot(kernel, archive, disk, b"VBOX_DEBIAN_PERSISTED")
        check_capacity(disk, expected)
        print(f"\nPASS R2D Debian startup and disk capacity (growth enabled: {grow})")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
