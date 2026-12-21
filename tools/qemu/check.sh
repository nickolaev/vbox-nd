#!/bin/sh
# Runs native SH4 routines with disk I/O simulated against a regular image.
set -eu
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
update=$1
build=$2
: "${SH_CC:?Set SH_CC to a static SH4 C compiler}"
: "${QEMU_SH4:?Set QEMU_SH4 to qemu-sh4 or qemu-sh4-static}"
root=$(python3 "$repo/tools/qemu/prepare.py" "$update" "$build")
"$SH_CC" -O0 -static -no-pie -Wall -Wextra -Werror "$repo/tools/qemu/mainssh_name_probe.c" -o "$build/qemu/scanner"
"$SH_CC" -O0 -static -no-pie -Wall -Wextra -Werror "$repo/tools/qemu/phase1_fat_probe.c" -o "$build/qemu/fat"
timeout 30 "$QEMU_SH4" "$build/qemu/scanner" "$build/qemu/loader.bin" "$build/qemu/script.img" "$build/vbox-usb.img" dispatch
folder=$(cat "$build/qemu/folder")
for item in KERNEL ROOTFS; do
    case "$item" in
      KERNEL) source="$build/extracted/kernel.img" ;;
      ROOTFS) source="$root" ;;
    esac
    timeout 30 "$QEMU_SH4" "$build/qemu/fat" "$build/qemu/loader.bin" "$build/vbox-usb.img" "$source" "/$folder/$item.IMG" normal
done
