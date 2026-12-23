"""Assemble the offline Debian SH4 tree and the matching legacy bootstrap."""
import re
import shutil
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path

import bootstrap
import usb
from rootfs import debugfs

TOOLS = Path(__file__).resolve().parents[1] / "tools/debian"
MIB = 1024**2


def options(hostname, size):
    if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", hostname):
        raise ValueError("VBOX_HOSTNAME must be a single DNS label")
    match = re.fullmatch(r"([1-9][0-9]*)([MG])", size)
    if not match:
        raise ValueError("ROOTFS_SIZE must be in MiB or GiB, e.g. 2048M or 2G")
    amount = int(match[1]) * MIB * (1024 if match[2] == "G" else 1)
    if amount < 1024 * MIB or usb.DEBIAN_START + amount // usb.SECTOR > 2**32:
        raise ValueError("ROOTFS_SIZE outside supported MBR range")
    return amount


def expire_admin(shadow):
    # Apply once during image assembly, including for previously prepared caches.
    # Updating the existing inode preserves shadow's owner, group and permissions.
    lines = shadow.read_text().splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.startswith("admin:")]
    if len(matches) != 1:
        raise ValueError("expected one admin account in /etc/shadow")
    index = matches[0]
    fields = lines[index].split(":")
    if len(fields) != 9 or not fields[1].startswith("$"):
        raise ValueError("admin password not configured")
    fields[2] = "0"
    lines[index] = ":".join(fields)
    shadow.write_text("".join(lines))


def configure(root, hostname, grow, file_root=False):
    if file_root and grow:
        raise ValueError("file-backed root must be fixed size")
    for directory in ("dev", "proc", "sys", "run", "usr/local/sbin"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    # SH4 useradd under qemu-user can fail while copying /etc/skel.
    home = root / "home/admin"
    for src in (root / "etc/skel").iterdir():
        if src.is_file():
            shutil.copy(src, home / src.name)
            shutil.chown(home / src.name, home.stat().st_uid, home.stat().st_gid)
    etc = root / "etc"
    (etc / "hostname").write_text(hostname + "\n")
    (etc / "hosts").write_text(f"127.0.0.1 localhost\n127.0.1.1 {hostname}\n::1 localhost\n")
    (etc / "resolv.conf").symlink_to("/run/resolv.conf")
    (etc / "mtab").unlink(missing_ok=True)
    (etc / "mtab").symlink_to("/proc/self/mounts")
    (etc / "machine-id").write_text("")
    if grow:
        (etc / "vbox-grow-root").touch()
    if not file_root:
        (etc / "vbox-swap-mib").write_text("512\n")
    for name in ("init", "reboot", "poweroff", "halt"):
        target = root / "usr/sbin" / name
        target.unlink(missing_ok=True)
        target.symlink_to("../local/sbin/vbox-stop" if file_root and name != "init" else "../bin/busybox")
    services = ["vbox-start", "vbox-lease"]
    if not file_root:
        services.append("vbox-swap")
    if file_root:
        services.append("vbox-stop")
    for name in services:
        target = root / "usr/local/sbin" / name
        shutil.copyfile(TOOLS / name, target)
        target.chmod(0o755)
    shutil.copyfile(TOOLS / ("file-inittab" if file_root else "inittab"), etc / "inittab")
    expire_admin(etc / "shadow")
    (etc / "ssh/sshd_config.d/00-vbox.conf").write_text(
        "PermitRootLogin no\nUsePAM yes\nPasswordAuthentication yes\nPermitEmptyPasswords no\nAllowUsers admin\n")
    packages = {line.split()[0].split(":")[0] for line in (etc / "vbox-packages").read_text().splitlines()}
    missing = set((TOOLS / "packages").read_text().split()) - packages
    applets = set((etc / "vbox-applets").read_text().split())
    missing |= {"init", "udhcpc", "getty", "reboot", "halt", "poweroff"} - applets
    if missing:
        raise ValueError(f"missing packages or BusyBox applets: {sorted(missing)}")


def verify(image):
    subprocess.run(["e2fsck", "-fn", image], check=True)
    with image.open("rb") as source:
        source.seek(1024)
        sb = source.read(128)
    reserved, free = struct.unpack_from("<II", sb, 8)
    available = (free - reserved) * (1024 << struct.unpack_from("<I", sb, 24)[0])
    print(f"Debian rootfs: {available // MIB} MiB available to non-root users")
    if available < 256 * MIB:
        raise ValueError("less than 256 MiB available for packages, increase ROOTFS_SIZE")
    if not re.search(r"^sudo:[^:]*:[0-9]+:.*\badmin\b", debugfs(image, "cat /etc/group"), re.MULTILINE):
        raise ValueError("admin missing from sudo group")
    if not re.search(r"^admin:\$[^:]+:0:", debugfs(image, "cat /etc/shadow"), re.MULTILINE):
        raise ValueError("admin password must be set and expired")
    if "Mode:  04755" not in debugfs(image, "stat /usr/bin/sudo"):
        raise ValueError("sudo must be setuid")


def build(original, output, cache, hostname, size, grow, file_root=False):
    amount = options(hostname, size)
    image = output / "rootfs-debian.ext2"
    ramdisk = output / "rootfs-bootstrap.ext2"
    identity = str(uuid.uuid4())
    with tempfile.TemporaryDirectory(prefix="vbox-debian-") as directory:
        root = Path(directory) / "root"
        root.mkdir()
        subprocess.run(["tar", "--numeric-owner", "-xpf", cache / "rootfs.tar", "-C", root], check=True)
        configure(root, hostname, grow, file_root)
        bootstrap.install_modules(original, root)
        tuner = cache / "tuner"
        if tuner.exists():
            if file_root:
                raise ValueError("tuner bundle is supported only on partitioned Debian images")
            import stapi_image
            stapi_image.install(original, root, tuner / "bridge")
        if file_root:
            marker = (identity + "\n").encode()
            (output / "file-root.txt").write_bytes(marker)
            bootstrap.build(original, ramdisk, identity, None, root, usb.file_name(marker), amount)
        else:
            bootstrap.build(original, ramdisk, identity, cache / "grow", root)
        shutil.copyfile(root / "etc/vbox-packages", output / "packages.tsv")
        # Stage locally to avoid thousands of small writes to a shared volume.
        staged = root.parent / "root.ext2"
        with staged.open("xb") as file:
            file.truncate(amount)
        subprocess.run(["mke2fs", "-q", "-F", "-t", "ext2", "-b", "4096", "-m", "1",
                        "-L", "vbox-debian", "-U", identity, "-d", root, staged], check=True)
        verify(staged)
        subprocess.run(["cp", "--sparse=always", staged, image], check=True)
    return ramdisk, image


def verify_pair(directory):
    """Check root identity and compare the installed drivers with the vendor files."""
    image = directory / "rootfs-debian.ext2"
    ramdisk = directory / "rootfs-bootstrap.ext2"
    original = directory / "rootfs-original.ext2"
    verify(image)
    with image.open("rb") as source:
        source.seek(1024 + 104)
        identity = uuid.UUID(bytes=source.read(16))
    if f"uuid={identity}" not in debugfs(ramdisk, "cat /sbin/init").splitlines():
        raise ValueError("bootstrap UUID does not match Debian root")
    with tempfile.TemporaryDirectory(prefix="vbox-verify-") as directory_name:
        temp = Path(directory_name)
        bootstrap.install_modules(original, temp)
        modules = list(temp.rglob("*.ko"))
        if len(modules) != 16:
            raise ValueError("unexpected stock module count")
        for module in modules:
            path = module.relative_to(temp)
            installed = temp / "installed" / path
            bootstrap.extract(image, str(path), installed)
            if installed.read_bytes() != module.read_bytes():
                raise ValueError(f"stock module mismatch: {path}")
    print(f"Verified Debian root UUID {identity} and all 16 stock modules")
