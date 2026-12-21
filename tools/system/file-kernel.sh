#!/bin/sh
# Build a test-only R2D kernel for the FAT + loop smoke test. From vbox-nd:
# sh tools/system/file-kernel.sh [build/system]
# Requires Docker with Linux containers. Keeps the Tuxboot zImage.
set -eu
out=${1:-build/system}
mkdir -p "$out"
out=$(cd "$out" && pwd -P)
test ! -e "$out/file-zImage" || { echo "file-zImage already exists in $out" >&2; exit 1; }
docker run --rm -i -v "$out:/out" debian:trixie-slim sh -es <<'BUILD'
export DEBIAN_FRONTEND=noninteractive
# Use the distribution's native SH4 cross compiler with the tested 6.1 sources.
echo 'deb http://deb.debian.org/debian-security bookworm-security main' > /etc/apt/sources.list.d/kernel.list
apt-get update
apt-get install -y --no-install-recommends build-essential bc bison flex libssl-dev libelf-dev \
    xz-utils linux-source-6.1=6.1.195-1 gcc-sh4-linux-gnu rsync kmod cpio </dev/null
echo 'cb39e54e77a54f91213bae60a7d3a77bc22236b0d2ce4cd595cd083f47df7004  /usr/src/linux-source-6.1.tar.xz' | sha256sum -c -
tar xJf /usr/src/linux-source-6.1.tar.xz
export ARCH=sh CROSS_COMPILE=sh4-linux-gnu-
cd /linux-source-6.1
# This source has a partial SH byte-cmpxchg backport without its header.
# Restore the prior 32-bit-only implementation for the test kernel. Any
# unsupported cmpxchg size causes a link error instead of silently compiling.
sed -i '/linux\/cmpxchg-emu.h/d; /^\s*case 1:$/,+1d' arch/sh/include/asm/cmpxchg.h
make rts7751r2dplus_defconfig
scripts/config -d CMDLINE_OVERWRITE -d CMDLINE_EXTEND --set-str CMDLINE '' \
    -e BLK_DEV_INITRD -e RD_GZIP -e DEVTMPFS -e DEVTMPFS_MOUNT -e BLK_DEV_LOOP \
    -e BLK_DEV_RAM --set-val BLK_DEV_RAM_SIZE 32768 -e EXT2_FS -e FAT_FS -e VFAT_FS \
    -e NLS -e NLS_CODEPAGE_437 -e NLS_ISO8859_1 -e NLS_UTF8 \
    -e TMPFS -e PROC_FS -e SYSFS -e BINFMT_ELF -e BINFMT_SCRIPT -e UNIX98_PTYS \
    -e NET -e INET -e PACKET -e UNIX -e SERIAL_SH_SCI_CONSOLE -e SH_FPU \
    -e SCSI -e BLK_DEV_SD -e ATA -e PATA_PLATFORM -e MSDOS_PARTITION \
    -d SOUND -d USB_SUPPORT -d USB -d MTD -d FB -d DRM -d MODULES -d DEBUG_KERNEL \
    -d DEBUG_INFO -d KALLSYMS -d SECURITY -d NETDEVICES -d WLAN -d INPUT_MOUSE \
    -d HID -d NETWORK_FILESYSTEMS -d WERROR -d IPV6 -d EXT4_FS -d EXT3_FS
make olddefconfig
cp .config /out/file-kernel.config
make -j6 zImage
cp arch/sh/boot/zImage /out/file-zImage
BUILD
