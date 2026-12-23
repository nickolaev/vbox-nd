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
export SSH_ASKPASS=/run/askpass SSH_ASKPASS_REQUIRE=force
# The generated helper reads the password at invocation time.
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "$SMOKE_PASSWORD"\n' > "$SSH_ASKPASS"
chmod 700 "$SSH_ASKPASS"
set -- ssh -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/run/known_hosts \
    -o PreferredAuthentications=password -o NumberOfPasswordPrompts=1
export SMOKE_PASSWORD='VBox-Qemu-91-test'
if [ -x /usr/local/lib/vbox-tv/start ]; then
    # sysinit runs before the normal respawn action. Test the actual HTTPS
    # service on loopback and exercise the web-first ordering on tuner images.
    /usr/local/lib/vbox-tv/start &
    gateway=$!
    attempts=0
    until ss -H -ltn 'sport = :8080' | grep -q 8080; do
        if ! kill -0 "$gateway" || [ "$attempts" -ge 60 ]; then
            cat /run/vbox-tv.log
            exit 1
        fi
        sleep 1
        attempts=$((attempts+1))
    done
    login() {
        curl -sS --cacert /var/lib/vbox-tv/gateway.pem -o /dev/null -w '%{http_code}' \
            -H 'Origin: https://127.0.0.1:8080' -H 'Content-Type: application/json' \
            --data-binary @- https://127.0.0.1:8080/api/login
    }
    if [ ! -e /vbox-first-boot ]; then
        test "$(echo '{"password":"admin"}' | login)" = 409
        test "$(printf '{"password":"admin","new_password":"%s"}' "$SMOKE_PASSWORD" | login)" = 200
        echo "HTTPS password change completed"
    fi
    test "$(printf '{"password":"%s"}' "$SMOKE_PASSWORD" | login)" = 200
    kill "$gateway"
    wait "$gateway"
elif [ ! -e /vbox-first-boot ]; then
    grep -q '^admin:[^:]*:0:' /etc/shadow
    # passwd flushes pending terminal input. Wait for each prompt before replying.
    python3 - "$@" -tt admin@127.0.0.1 <<'PY'
import os
import subprocess
import sys

password = os.environ["SMOKE_PASSWORD"].encode()
with subprocess.Popen(sys.argv[1:], env=dict(os.environ, SMOKE_PASSWORD="admin", LC_ALL="C"),
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                      stderr=subprocess.STDOUT) as ssh:
    for answer in (b"admin", password, password):
        prompt = b""
        while not prompt.lower().rstrip().endswith(b"password:"):
            data = os.read(ssh.stdout.fileno(), 1024)
            if not data:
                raise RuntimeError("SSH password change prompt missing")
            prompt += data
        ssh.stdin.write(answer + b"\n")
        ssh.stdin.flush()
    ssh.communicate(timeout=30)
PY
    echo "SSH password change completed"
fi
grep -q '^admin:[^:]*:[1-9][0-9]*:' /etc/shadow
# The remote shell evaluates both id commands.
# shellcheck disable=SC2016
printf '%s\n' "$SMOKE_PASSWORD" | "$@" admin@127.0.0.1 \
    'set -e; test "$(id -un)" = admin; test "$(sudo -S id -u)" = 0; echo "SSH and sudo OK"'
if [ -e /vbox-first-boot ]; then
    sha256sum -c /vbox-first-boot
    if command -v gcc >/dev/null; then /tmp/hello; fi
    trap - EXIT
    echo VBOX_DEBIAN_PERSISTED
    if [ -e /.bootstrap/root-loop ]; then /sbin/reboot; fi
    exit 0
fi
apt-get --version > /run/apt-version
head -1 /run/apt-version
dpkg --audit > /run/audit
test ! -s /run/audit
if command -v gcc >/dev/null; then
    echo 'int main(void) { return 0; }' > /tmp/hello.c
    gcc /tmp/hello.c -o /tmp/hello
    /tmp/hello
    echo "Native SH4 compilation OK"
fi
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
