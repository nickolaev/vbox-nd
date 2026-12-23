# SH4 system emulation

QEMU's `r2d` machine represents an RTS7751R2D board. The VBox runs an
STxH205 on a B2064 board. This workflow uses the Linux 5.15.18 SH4 kernel
from QEMU's upstream Tuxboot functional test to exercise the generated
userspace. The kernel is obtained from
`https://storage.tuxboot.com/20230331/sh4/zImage` and checked against
SHA-256 `29d9b2aba604a0f53a5dc3b5d0f2b8e35d497de1129f8ee5139eb6fdf0db692f`.

The test boots `rootfs-ssh.ext2` as a snapshot, so QEMU writes to a
temporary overlay. Guest networking is disabled. The kernel command line
uses `init=/bin/sh` and exposes the guest shell on the second serial port.
The automated smoke test passes a command to the shell as a kernel boot
argument. The shell prints a marker before starting an interactive shell.
This avoids sending characters to the emulated serial input during startup.
The marker is split in the command line so the kernel's command-line log
cannot produce a false pass. The test reports a guest panic immediately and
observes the guest briefly after the marker before reporting success.

The system test has booted the generated VBox ext2 filesystem and executed
a shell command under QEMU. It does not run the VBox kernel, emulate VBox
peripherals, start the normal VBox init system, or verify its SSH and hardware
drivers. Real-device tests remain necessary for those paths.

QEMU 7.2 has occasionally produced SIGSEGV or SIGILL in the PID 1 shell,
causing a guest kernel panic. It occurred both during serial input and in a
separate test without input, so the precise cause is not established.
Interactive serial input remains available through `make system-boot`.
A guest panic always fails the automated test.

## Debian profile

Run `make system-smoke ROOTFS=debian OUT=build-debian SYSTEM_OUT=build/system`
after preparing the R2D kernel and building a Debian image. The test copies
the disk to disposable sparse storage and gives it another 128 MiB. R2D
provides one IDE disk and no ram0. The harness therefore repacks the
bootstrap programs into an initramfs and transfers them to a separate
tmpfs so the production partition discovery and pivot_root path run.

A test-only BusyBox init action checks the hostname, verifies that TCP port
23 has no listener on either boot, and tests the SSH chroot's kernel random
device. Plain images change the expired admin password over interactive
loopback SSH. Tuner images do so through the installed HTTPS service, verifying
its certificate on both boots. Both paths check a fresh SSH login, sudo, APT
startup and dpkg audit.
With GCC installed it also compiles and executes a C program. The harness checks the MBR and ext2 sizes directly. It then
boots the same test disk again with more tail space, verifies that the
SSH key, changed password and any compiled program persisted, and checks that expansion did not run again.
No guest NIC is attached. This does not test the actual bootloader handoff,
USB timing, real DHCP server, vendor module loading, or sid compatibility
with the stock 3.4 kernel.

## File-backed Debian

The Tuxboot 5.15.18 test kernel lacks the required VFAT and loop drivers.
`sh tools/system/file-kernel.sh build/system` builds an additional R2D
`file-zImage` with VFAT, NLS, loop, ext2, initrd and RAM block-device
support. Docker selects the container platform. The script installs
Debian's `gcc-sh4-linux-gnu` cross-compiler and verifies the pinned Debian
Linux 6.1.195 source archive before building.
The source snapshot lacks a header for a partial SH byte-cmpxchg backport.
The build script drops the affected byte case for this test-only kernel.
The stock VBox kernel in the USB payload remains byte-identical to the
VJ.2.66 image.

For `ROOTFS=debian-file`, the smoke harness boots the gzip payload of the
generated bootstrap directly on ram0 with a disposable copy of the FAT
disk. It passes `ro` to reproduce the stock kernel's initial read-only
mount. The bootstrap must remount ram0 writable to record its loop device
and shutdown action. The harness injects an init action into the test
copy of the inner ext2 filesystem. Two boots test password SSH on
loopback, sudo, optional compilation,
host-key persistence, the private FAT mount, and shutdown through the real
PID 1 restart action. Each run checks the unchanged MBR and clean ext2
superblock. Additional disposable trials remove or truncate the FAT file,
alter its ext2 UUID and simulate a busy loop association. These must fail
before the Debian handoff. No external networking or physical USB device
is used.
