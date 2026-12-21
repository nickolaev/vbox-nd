"""Assemble the Debian boot ramdisk and extract the VJ.2.66 driver set."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from rootfs import debugfs

TOOLS = Path(__file__).resolve().parents[1] / "tools/debian"
MODULES = "root/modules_b2064_h207_ST40_LINUX_32BITS"
RELEASE = "3.4.100_stm24_0309.3-rc1-B2064_h205-STSDK"
STAPI = ("sttbx_early_core", "stos_core", "stsys_ioctl", "ics", "ics_user",
         "embx", "embxmailbox", "mme", "mme_user", "lxload",
         "stapi_core_stripped", "stapi_ioctl_stripped")


def extract(original, source, target, mode=0o644):
    target.parent.mkdir(parents=True, exist_ok=True)
    debugfs(original, f'dump /{source} "{target}"')
    if not target.is_file() or not target.stat().st_size:
        raise ValueError(f"missing stock file {source}")
    target.chmod(mode)


def install_modules(original: Path, root: Path):
    """Keep the original loader's relative paths and avoid running vendor init."""
    (root / ".bootstrap").mkdir(exist_ok=True)
    for name in (*[f"{mod}.ko" for mod in STAPI],
                 "load_env.sh", "load_modules.sh", "load_modules_list_32BITS.txt",
                 "unload_modules.sh", "unload_modules_list_32BITS.txt",
                 "companion_h205_audio.bin", "companion_h205_video_Ax.bin"):
        extract(original, f"{MODULES}/{name}", root / MODULES / name,
                0o755 if name.endswith(".sh") else 0o644)
    (root / "root/modules").symlink_to(Path(MODULES).name)
    for mod in ("aba2030", "emidrv", "vcast"):
        path = f"usr/local/bin/{mod}/bin/{mod}.ko"
        extract(original, path, root / path)
    for name in ("load", "unload"):
        path = f"usr/local/bin/aba2030/bin/{name}"
        extract(original, path, root / path, 0o755)
    extract(original, "root/cimax+usb_driver.ko", root / "root/cimax+usb_driver.ko")
    for name in ("cimax+_usbdvb.bin", "cimax+usb.cfg", "lpm_fwSTxH205.elf"):
        extract(original, f"lib/firmware/{name}", root / "usr/lib/firmware" / name)
    # This kernel delegates request_firmware to userspace. The vendor mdev
    # applet includes firmware support, unlike some Debian BusyBox builds.
    extract(original, "bin/busybox", root / "usr/local/lib/vbox/busybox", 0o755)
    (root / "usr/local/lib/vbox/mdev").symlink_to("busybox")
    for module in [*(root / MODULES).glob("*.ko"), *(root / "usr/local/bin").glob("*/bin/*.ko"),
                 root / "root/cimax+usb_driver.ko"]:
        if b"vermagic=" + RELEASE.encode() + b" " not in module.read_bytes():
            raise ValueError(f"wrong stock module release: {module}")
    helper = root / "usr/local/sbin/load-vbox-modules"
    helper.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TOOLS / helper.name, helper)
    helper.chmod(0o755)


def copy_libraries(root, tree, programs):
    """Resolve SH4 dependencies in the Debian tree without executing guest code."""
    pending = list(programs)
    installed = set()
    while pending:
        elf = pending.pop()
        output = subprocess.check_output(["readelf", "-Wd", str(elf)], text=True,
                                         env={**os.environ, "LC_ALL": "C"})
        for name in re.findall(r"\(NEEDED\).*?\[([^]]+)\]", output):
            if name in installed:
                continue
            if Path(name).name != name:
                raise ValueError(f"unexpected library path: {name}")
            library = root / "usr/lib/sh4-linux-gnu" / name
            if not library.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"library escapes Debian tree: {library}")
            target = tree / "lib" / name
            shutil.copy(library, target)
            installed.add(name)
            pending.append(target)
    if "ld-linux.so.2" not in installed:
        raise ValueError("missing SH4 dynamic loader")


def build(original: Path, destination: Path, uuid: str, grow: Path | None, root: Path,
          folder: str = "", size: int = 0):
    uuid = str(UUID(str(uuid)))
    with tempfile.TemporaryDirectory(prefix="vbox-bootstrap-") as directory:
        tree = Path(directory)
        for name in ("bin", "sbin", "lib", "dev", "etc", "proc", "sys", "newroot", "tmp", "run"):
            (tree / name).mkdir()
        busybox = tree / "bin/busybox"
        applets = ["sh", "mount", "umount", "mdev", "sleep", "rm", "sync", "pivot_root"]
        programs = []
        if folder:
            if folder != "D" + uuid[:7].upper() or not 0 < size < 2**32 or grow is not None:
                raise ValueError("invalid file root parameters")
            # Static interpreter remains executable while pivoting back at shutdown.
            shutil.copy(root / "usr/bin/busybox", busybox)
            applets.extend(["cat", "od", "tr", "stat", "losetup"])
            (tree / "media").mkdir(mode=0o700)
            shutil.copy(TOOLS / "file-shutdown", tree / "cleanup")
            (tree / "cleanup").chmod(0o755)
            source = (TOOLS / "file-init").read_text().replace("@NAME@", folder)
            source = source.replace("@BYTES@", str(size)).replace("@HEX@", UUID(uuid).hex)
        else:
            if grow is None:
                raise ValueError("missing grow helper")
            extract(original, "bin/busybox", busybox, 0o755)
            programs.append(busybox)
            shutil.copyfile(grow, tree / "sbin/grow")
            (tree / "sbin/grow").chmod(0o755)
            source = (TOOLS / "bootstrap-init").read_text()
        for applet in applets:
            (tree / "bin" / applet).symlink_to("busybox")
        for name in (("e2fsck",) if folder else ("e2fsck", "resize2fs")):
            tool = tree / "sbin" / name
            shutil.copy(root / "usr/sbin" / name, tool)
            programs.append(tool)
        copy_libraries(root, tree, programs)
        init = tree / "sbin/init"
        init.write_text(source.replace("@UUID@", uuid))
        init.chmod(0o755)
        with destination.open("xb") as image:
            image.truncate(16 * 1024 * 1024)
        subprocess.run(["mke2fs", "-q", "-t", "ext2", "-F", "-d", tree, destination], check=True)
        # No CAP_MKNOD is needed in the builder. The kernel opens this before PID 1.
        debugfs(destination, "mknod console c 5 1", True)
        debugfs(destination, "link /console /dev/console", True)
        debugfs(destination, "unlink /console", True)
        debugfs(destination, "set_inode_field /dev/console mode 020600", True)
        subprocess.run(["e2fsck", "-fn", destination], check=True)
