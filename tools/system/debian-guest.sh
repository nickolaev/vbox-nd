#!/bin/sh
# Injected by the R2D harness only. There is no NIC, just guest loopback.
set -eu
trap 'echo VBOX_SMOKE_FAILED' EXIT
export PATH=/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
test "$(hostname)" = "$(cat /etc/hostname)"
test ! -e /etc/vbox-grow-root
if [ -f /etc/vbox-swap-mib ] && [ "$(cat /etc/vbox-swap-mib)" != 0 ]; then
    test "$(stat -c %s /swapfile)" = "$(( $(cat /etc/vbox-swap-mib) * 1048576 ))"
    grep -q '^/swapfile ' /proc/swaps
    echo "Swap active"
fi
test "$(stat -c '%F %a %t:%T' /run/sshd/dev/urandom)" = 'character special file 666 1:9'
# Check all listening addresses, including IPv6, on both boots.
listeners=$(ss -H -ltn 'sport = :23')
test -z "$listeners"
echo "Telnet port closed"
key=/etc/ssh/ssh_host_ed25519_key
test -s "$key"
if [ -e /vbox-first-boot ]; then
    sha256sum -c /vbox-first-boot
    /tmp/hello
    trap - EXIT
    echo VBOX_DEBIAN_PERSISTED
    if [ -e /.bootstrap/root-loop ]; then /sbin/reboot; fi
    exit 0
fi
printf '#!/bin/sh\necho admin\n' > /run/askpass
chmod 700 /run/askpass
export SSH_ASKPASS=/run/askpass SSH_ASKPASS_REQUIRE=force
printf 'admin\n' | ssh -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/run/known_hosts \
    -o PreferredAuthentications=password -o NumberOfPasswordPrompts=1 admin@127.0.0.1 \
    'set -e; test "$(id -un)" = admin; test "$(sudo -S id -u)" = 0; echo "SSH and sudo OK"'
apt-get --version > /run/apt-version
head -1 /run/apt-version
dpkg --audit > /run/audit
test ! -s /run/audit
echo 'int main(void) { return 0; }' > /tmp/hello.c
gcc /tmp/hello.c -o /tmp/hello
/tmp/hello
echo "Native SH4 compilation OK"
df -h /
sha256sum "$key" > /vbox-first-boot
sync
if [ -e /.bootstrap/root-loop ]; then
    grep -q '^/dev/loop[0-9]* / ext2 rw' /proc/mounts
    grep -q ' /.bootstrap/media vfat rw' /proc/mounts
    echo VBOX_DEBIAN_READY
    /sbin/reboot
    trap - EXIT
    exit 0
fi
if [ -f /etc/vbox-swap-mib ] && [ "$(cat /etc/vbox-swap-mib)" != 0 ]; then
    swapoff /swapfile
fi
mount -o remount,ro /
trap - EXIT
echo VBOX_DEBIAN_READY
