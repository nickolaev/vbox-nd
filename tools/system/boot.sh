#!/bin/sh
# Alternate r2d kernel and a disposable copy-on-write VBox root filesystem.
set -eu
[ "$#" -eq 2 ] || [ "$#" -eq 3 ] || { echo "usage: $0 KERNEL_ZIMAGE ROOTFS_EXT2 [--smoke]" >&2; exit 2; }
kernel=$1
rootfs=$2
test -f "$kernel" && test -f "$rootfs"
args='root=/dev/sda rootwait console=ttySC1,115200 noiotrap init=/bin/sh'
if [ "$#" -eq 3 ]; then
    [ "$3" = --smoke ] || { echo "unknown option: $3" >&2; exit 2; }
    args="$args -- -c \"printf VBOX_%s ND_R2D_SHELL_OK; exec /bin/sh\""
fi
exec qemu-system-sh4 -M r2d -cpu sh7785 -m 256 -kernel "$kernel" \
    -drive "file=$rootfs,if=ide,format=raw,snapshot=on" \
    -append "$args" \
    -nic none -nographic -monitor none -serial null -serial stdio -no-reboot
