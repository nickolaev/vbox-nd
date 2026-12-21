#!/usr/bin/env python3
"""Enable password SSH for root in a copied ext2 image using debugfs."""
import argparse
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT_HASH = "$6$f648c6de3c4a6ac1$DN3arz9HgunGbHsjNwGe0T.C2xrVHM0FTWIlxqcTbQCibj1dxn3wtX.O65Act1QwjhCtTq9CD/5BkHUYWZGO40"
INIT = """#!/bin/sh
set -eu
PATH=/sbin:/bin:/usr/sbin:/usr/bin
case "${1:-}" in
  start)
    mkdir -p /var/empty/sshd /var/run
    chmod 755 /var/empty /var/empty/sshd
    mkdir -p /etc/config/openssh
    if [ ! -s /etc/config/openssh/ssh_host_rsa_key ]; then
      /usr/bin/ssh-keygen -q -t rsa -f /etc/config/openssh/ssh_host_rsa_key -N ''
    fi
    chmod 600 /etc/config/openssh/ssh_host_rsa_key
    cp /etc/config/openssh/ssh_host_rsa_key /etc/openssh/ssh_host_rsa_key
    /usr/sbin/sshd -t -f /etc/openssh/sshd_config
    start-stop-daemon --start --quiet --pidfile /var/run/sshd.pid --exec /usr/sbin/sshd
    ;;
  stop) start-stop-daemon --stop --quiet --oknodo --pidfile /var/run/sshd.pid --exec /usr/sbin/sshd ;;
  restart) "$0" stop; "$0" start ;;
  *) exit 2 ;;
esac
"""


def debugfs(image, command, write=False):
    result = subprocess.run(
        ["debugfs", *(["-w"] if write else []), "-R", command, str(image)],
        capture_output=True, text=True, check=True, env={**os.environ, "LC_ALL": "C"},
    )
    if any(error in result.stderr.lower() for error in (
        "file not found", "not found by", "command not found", "error", "could not",
    )):
        raise RuntimeError(result.stderr)
    return result.stdout


def patch(source, destination):
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(prefix="vbox-rootfs-") as directory:
        temp = Path(directory)
        for name in ("shadow", "sshd_config"):
            location = "/etc/shadow" if name == "shadow" else "/etc/openssh/sshd_config"
            debugfs(source, f'dump {location} "{temp / name}"')
        shadow = (temp / "shadow").read_text()
        shadow, n = re.subn(r"(?m)^root:[^:]*:", lambda _: "root:" + ROOT_HASH + ":", shadow)
        if n != 1:
            raise ValueError("expected exactly one root shadow entry")
        config = (temp / "sshd_config").read_text()
        # OpenSSH uses the first occurrence of each directive.
        for key in ("PermitRootLogin", "PasswordAuthentication", "PermitEmptyPasswords"):
            config = re.sub(rf"(?mi)^\s*{key}\s+[^\n]*\n", "", config)
        config += "\nPermitRootLogin yes\nPasswordAuthentication yes\nPermitEmptyPasswords no\n"
        edits = {
            "/etc/shadow": (shadow, 0o100600),
            "/etc/openssh/sshd_config": (config, 0o100600),
            "/etc/init.d/sshd": (INIT, 0o100755),
        }
        shutil.copyfile(source, destination)
        for index, (path, (content, mode)) in enumerate(edits.items()):
            host = temp / str(index)
            host.write_text(content)
            debugfs(destination, f"rm {path}", True)
            debugfs(destination, f'write "{host}" {path}', True)
            for field, value in (("mode", f"0{mode:o}"), ("uid", "0"), ("gid", "0")):
                debugfs(destination, f"set_inode_field {path} {field} {value}", True)
            verify = temp / f"verify{index}"
            debugfs(destination, f'dump {path} "{verify}"')
            if verify.read_text() != content:
                raise RuntimeError(f"verification failed for {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    patch(args.source, args.destination)
