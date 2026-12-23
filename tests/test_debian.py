"""Profile selection, guest setup and DHCP lease lifecycle without a network."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import debian

import build


class Debian(unittest.TestCase):
    def test_options(self):
        self.assertEqual(debian.options("vbox", "2G"), 2**31)
        self.assertEqual(debian.options("lab-01", "1536M"), 1536 * 2**20)
        for name in ("", "-lab", "lab-", "lab.local", "a" * 64, "x\ny"):
            with self.assertRaises(ValueError):
                debian.options(name, "2G")
        for size in ("0", "512M", "2GB", "-2G", "2048G"):
            with self.assertRaises(ValueError):
                debian.options("vbox", size)

    def test_profile_selection(self):
        def command(*args):
            env = dict(os.environ)
            env.pop("ROOTFS", None)
            return subprocess.check_output(
                ["make", "-n", "docker-image", "UPDATE=test", *args], cwd=REPO, env=env, text=True)
        self.assertNotIn("--rootfs debian", command())
        result = command("ROOTFS=debian")
        self.assertIn('--hostname "vbox" --size "2G" --grow "yes"', result)
        self.assertIn("--network none", result)

        file_args = command("ROOTFS=debian-file")
        self.assertIn('--rootfs debian-file', file_args)
        self.assertIn('--grow "no"', file_args)

    def test_debian_tuner_defaults_to_vj26620_and_allows_override(self):
        with tempfile.TemporaryDirectory() as name:
            cache = Path(name) / "cache"
            (cache / "tuner").mkdir(parents=True)
            (cache / "tuner" / "bridge").touch()
            env = dict(os.environ)
            env.pop("ROOTFS", None)
            env.pop("UPDATE", None)
            env.pop("FIRMWARE_DIR", None)
            env.pop("DEBIAN_CACHE", None)
            def command(*args):
                return subprocess.check_output(
                    ["make", "-n", "image", f"DEBIAN_CACHE={cache}",
                     "FIRMWARE_DIR=/firmware", *args], cwd=REPO, env=env, text=True)
            default = command("ROOTFS=debian")
            self.assertIn('/firmware/SWUpdateAll_WithCleanUp__XTI_VJ.2.66.20.ub', default)
            self.assertIn('UPDATE to the vendor update image', command("ROOTFS=stock"))
            self.assertIn('UPDATE to the vendor update image', command("ROOTFS=debian-file"))
            self.assertIn('/my/old.ub', command("ROOTFS=debian", "UPDATE=/my/old.ub"))
            self.assertNotIn('XTI_VJ.2.66.20.ub', command("ROOTFS=debian", "UPDATE=/my/old.ub"))
            (cache / "tuner" / "bridge").unlink()
            self.assertIn('UPDATE to the vendor update image', command("ROOTFS=debian"))

    def test_vj26620_build_requires_partitioned_debian_with_tuner(self):
        for profile in ("stock", "debian", "debian-file"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                cache = path / "cache"
                cache.mkdir()
                (cache / "rootfs.tar").touch()
                (cache / "grow").touch()
                with patch.object(build, "extract", return_value={"update_sha256": build.VJ26620_SHA256}):
                    with self.assertRaisesRegex(ValueError, "requires partitioned Debian with the tuner bundle"):
                        build.build(path / "update", path / "out", profile, cache=cache)

    def test_file_build_rejects_growth_and_oversize_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            for args in ({"grow": True}, {"size": "4G"}):
                with self.assertRaises(ValueError):
                    build.build(None, out, "debian-file", **args)
                self.assertFalse(out.exists())

    def test_config(self):
        for grow, file_root in ((True, False), (False, False), (False, True)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name in ("etc/ssh/sshd_config.d", "etc/skel", "usr/sbin", "home/admin"):
                    (root / name).mkdir(parents=True)
                (root / "etc/vbox-packages").write_text((debian.TOOLS / "packages").read_text())
                (root / "etc/vbox-applets").write_text("init udhcpc getty reboot halt poweroff")
                shadow = root / "etc/shadow"
                original = "root:!:19000:0:99999:7:::\nadmin:$y$hash:20700:0:99999:7:::\n"
                shadow.write_text(original)
                shadow.chmod(0o640)
                debian.configure(root, "lab-01", grow, file_root)
                self.assertEqual(shadow.read_text(), original.replace(":20700:", ":0:"))
                self.assertEqual(shadow.stat().st_mode & 0o777, 0o640)
                self.assertEqual((root / "etc/vbox-swap-mib").exists(), not file_root)
                self.assertEqual((root / "usr/local/sbin/vbox-swap").exists(), not file_root)
                if not file_root:
                    self.assertEqual((root / "etc/vbox-swap-mib").read_text(), "512\n")
                self.assertEqual((root / "usr/local/sbin/vbox-stop").exists(), file_root)
                self.assertEqual("::restart:/.bootstrap/cleanup" in (root / "etc/inittab").read_text(), file_root)
                self.assertEqual((root / "usr/sbin/reboot").resolve().name,
                                 "vbox-stop" if file_root else "busybox")
                self.assertEqual((root / "etc/vbox-grow-root").exists(), grow)
                self.assertEqual((root / "etc/hostname").read_text(), "lab-01\n")
                self.assertIn("127.0.1.1 lab-01", (root / "etc/hosts").read_text())
                policy = (root / "etc/ssh/sshd_config.d/00-vbox.conf").read_text()
                self.assertIn("PermitRootLogin no", policy)
                self.assertIn("AllowUsers admin", policy)
                self.assertIn("UsePAM yes", policy)
                self.assertIn("PasswordAuthentication yes", policy)
                startup = (root / "usr/local/sbin/vbox-start").read_text()
                self.assertIn('-x "hostname:$(hostname)"', startup)
                self.assertIn("/usr/sbin/sshd", startup)
                self.assertNotIn("telnetd", startup + (root / "etc/inittab").read_text())

    def test_expiry_requires_one_configured_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            shadow = Path(tmp) / "shadow"
            row = "admin:$y$hash:0:0:99999:7:::\n"
            shadow.write_text(row)
            debian.expire_admin(shadow)
            self.assertEqual(shadow.read_text(), row)
            for invalid in ("", row * 2, row.replace("$y$hash", "!"), row.replace("$y$hash", "")):
                shadow.write_text(invalid)
                with self.assertRaises(ValueError):
                    debian.expire_admin(shadow)
                self.assertEqual(shadow.read_text(), invalid)

    def test_package_sets(self):
        base = (debian.TOOLS / "packages").read_text().splitlines()
        dev = (debian.TOOLS / "packages-dev").read_text().splitlines()
        self.assertTrue({"passwd", "libpam-modules", "openssl", "openssh-server",
                         "ca-certificates", "python3", "net-tools"} <= set(base))
        self.assertTrue({"build-essential", "gdb", "pkg-config"} <= set(dev))
        self.assertEqual(len(set(base + dev)), len(base + dev))

    def test_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("ip", "ifconfig", "busybox"):
                program = root / name
                program.write_text('#!/bin/sh\necho "$@" >> "$TRACE"\n')
                program.chmod(0o755)
            script = (debian.TOOLS / "vbox-lease").read_text()
            lease = root / "lease"
            lease.write_text(script.replace("/run/", tmp + "/").replace("/usr/local/lib/vbox/", ""))
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], TRACE=tmp + "/trace",
                       interface="eth0", ip="192.0.2.23", subnet="255.255.255.0",
                       router="192.0.2.1", dns="192.0.2.2 192.0.2.3")
            for event in ("bound", "renew", "deconfig"):
                subprocess.run(["sh", lease, event], env=env, check=True)
                expected = "" if event == "deconfig" else "nameserver 192.0.2.2\nnameserver 192.0.2.3\n"
                self.assertEqual((root / "resolv.conf").read_text(), expected)
            log = (root / "trace").read_text()
            self.assertIn("route replace default via 192.0.2.1 dev eth0", log)
            self.assertIn("eth0 192.0.2.23 netmask 255.255.255.0 up", log)
            self.assertEqual(log.count("ntpd"), 1)
