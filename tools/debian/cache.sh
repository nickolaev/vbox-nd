#!/bin/bash
# Prepare a disposable, configured Debian Ports tree under private SH4 binfmt.
set -euo pipefail
mapfile -t packages < tools/debian/packages
case ${DEBIAN_TOOLKIT:-standard} in
    standard) ;;
    development) mapfile -t -O "${#packages[@]}" packages < tools/debian/packages-dev ;;
    *) echo "DEBIAN_TOOLKIT must be standard or development" >&2; exit 1 ;;
esac
root=/tmp/debian-root
keyring=/usr/share/keyrings/debian-ports-archive-keyring.gpg
if [[ ${1:-} != --inside ]]; then
    debootstrap --foreign --arch=sh4 --variant=minbase --keyring="$keyring" \
        sid "$root" http://deb.debian.org/debian-ports
    parent_userns=$(readlink /proc/self/ns/user)
    export parent_userns
    exec unshare --user --mount --map-users=0,0,65536 --map-groups=0,0,65536 \
        bash "$0" --inside
fi
# Only register an interpreter on the private binfmt mount in a child user namespace.
[[ $(readlink /proc/self/ns/user) != "${parent_userns:?missing parent user namespace}" ]] || exit 1
mkdir /tmp/fmt
mount -t binfmt_misc binfmt_misc /tmp/fmt
printf '%s\n' ':vbox-sh4:M::\x7f\x45\x4c\x46\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x2a\x00:\xff\xff\xff\xff\xff\xff\xff\xfc\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff:/usr/bin/qemu-sh4-static:F' > /tmp/fmt/register
export DEBIAN_FRONTEND=noninteractive container=lxc
mount --rbind /proc "$root/proc"
chroot "$root" /debootstrap/debootstrap --second-stage
printf '#!/bin/sh\nexit 101\n' > "$root/usr/sbin/policy-rc.d"
chmod 755 "$root/usr/sbin/policy-rc.d"
cp "$keyring" "$root/etc/apt/trusted.gpg.d/"
cp /etc/resolv.conf "$root/etc/resolv.conf"
chroot "$root" apt-get update --error-on=any
chroot "$root" apt-get -y --no-install-recommends install "${packages[@]}"
chroot "$root" apt-get clean
# Use the packaged Ports keyring on the target, including future key updates.
echo 'deb [signed-by=/usr/share/keyrings/debian-ports-archive-keyring.gpg] http://deb.debian.org/debian-ports sid main' > "$root/etc/apt/sources.list"
rm "$root/etc/apt/trusted.gpg.d/debian-ports-archive-keyring.gpg"
test -s "$root$keyring"
chroot "$root" dpkg --audit > /tmp/audit
if [[ -s /tmp/audit ]]; then cat /tmp/audit; exit 1; fi
chroot "$root" useradd -M -s /bin/bash -G sudo admin
install -d -m 700 -o "$(chroot "$root" id -u admin)" -g "$(chroot "$root" id -g admin)" "$root/home/admin"
echo 'admin:admin' | chroot "$root" chpasswd
chroot "$root" passwd -l root
chroot "$root" dpkg-query -W > "$root/etc/vbox-packages"
chroot "$root" /bin/busybox --list > "$root/etc/vbox-applets"
chroot "$root" visudo -c
rm -f "$root"/etc/ssh/ssh_host_* "$root/usr/sbin/policy-rc.d" "$root/etc/resolv.conf"
rm -rf "$root/var/lib/apt/lists/"*
tar --numeric-owner --exclude=./dev --exclude=./proc --exclude=./sys -C "$root" -cf /cache/rootfs.tar.tmp .
mv /cache/rootfs.tar.tmp /cache/rootfs.tar
