# VBox development USB

[![Source checks](https://github.com/nickolaev/vbox-nd/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/nickolaev/vbox-nd/actions/workflows/check.yml)

Build a bootable USB drive for the VBox XTi 34xx using a stock VJ 2.66 or
VJ 2.66.20 kernel. The Debian profile turns a supported cable gateway into a DVB-C
server with automatic channel discovery, a web interface, an M3U playlist
and streaming over HTTPS or UDP. This independent project has been tested on one
XTi 3452-21. Other variants may differ.

| Profile | What you get | Storage |
| --- | --- | --- |
| [Stock](#build-with-containers) (default) | Vendor userspace with root SSH | About 1 GiB, FAT32 |
| [Debian](#debian-development-image) | Writable Debian SH4, SSH, sudo, optional TV gateway | About 3 GiB initially, expands on first boot, 512 MiB swap |
| [File-backed Debian](#file-backed-debian-on-an-existing-fat32-volume) | Debian trial on an existing FAT32 volume, without the tuner service | Fixed-size ext2 file, 2 GiB by default |

**Use an isolated network.** The stock image enables `root/root` over SSH.
Debian starts with `admin/admin`. The first person to sign in over SSH or
the optional HTTPS gateway sets the shared password for both and for sudo.
Complete this step before connecting other clients. Read [boot and recovery](#boot-and-recovery)
before writing a drive. A whole-disk write erases the destination.

## Bring your own firmware

Obtain the full **VJ 2.66.20 with device cleaning** update for XTi 34xx from
the [UK firmware page](https://vboxcomm.co.uk/firmware/). The partitioned
Debian TV build defaults to the file below after `make debian-tuner` creates
the tuner bridge in the selected cache.

```text
~/.local/share/vbox-nd/firmware/SWUpdateAll_WithCleanUp__XTI_VJ.2.66.20.ub
```

Its expected SHA-256 is `7800b616b8bc1b5b2a86eca9036e7cf076d3cd799ce1cb603e0521700f8cf9bd`.
Place the downloaded file there, or set `FIRMWARE_DIR` to its containing
directory. An explicit `UPDATE` path takes precedence, including an exported
`UPDATE` from your environment. The firmware remains outside the checkout.
The build checks its digest, which identifies the file but does not authenticate
the publisher. Generated images contain vendor material. Keep them out of
source releases. You do not need to flash the update to the device.

```sh
make debian-tuner
make docker-image ROOTFS=debian OUT=build/vj26620
make docker-verify ROOTFS=debian OUT=build/vj26620
```

For the partitioned Debian tuner profile, VJ 2.66.20 is the reference firmware
on the tested XTi 3452-21. It booted and passed tuner, playback and switching
tests on that device. A 30-minute playback run reported 12 transport continuity
events on two programmes and several brief frame-rate dips. The source of those
events is unknown.

VJ 2.66 is available from the [firmware guide](https://www.vboxcomm.eu/firmware/)
with SHA-256 `6c6f9dfa9f63112e82bfa584555dcfa7e70163e03cb5b24693ae6c30ac624452`.
Select it by passing its full update file as `UPDATE`. The builder
checks the complete file digest and takes the matching kernel, modules and
tuner libraries from that image. To build the supported VJ 2.66 Debian tuner
profile using the same source and cache, use a separate output directory:

```sh
make docker-image ROOTFS=debian OUT=build/vj266 UPDATE=/absolute/path/to/SWUpdateAll_WithCleanUp__XTI_VJ.2.66.ub
make docker-verify ROOTFS=debian OUT=build/vj266
```

Changing `UPDATE` selects the firmware for a new build. Switching a running
device requires booting or installing the desired USB image, with its matching
kernel and modules. Keep a verified recovery image of the existing installation.
The stock and file-backed profiles use VJ 2.66. VJ 2.66.20 currently requires
the partitioned Debian tuner profile and a freshly built tuner bridge. The
stock, file-backed and plain Debian profiles still require an explicit `UPDATE`.
automatic NAND fallback expects the established VJ 2.66 NAND baseline. The
bootloader replay (`docker-qemu`) covers VJ 2.66.

Project code is [GPL-2.0-or-later](LICENSING.md). See the [project history](HISTORY.md),
[third-party references](RELEASE.md) and [contribution guide](CONTRIBUTING.md).

## Build with containers

Use GNU Make, a POSIX shell and Docker with Linux containers. Run the
commands from the repository root in an environment where Docker can
bind-mount the checkout, firmware and output paths. The Docker engine
can run in a VM. Keep the firmware outside the checkout.

For the stock profile, export `UPDATE` with the full VJ 2.66 firmware path.
Unset it before a Debian TV build to use the 2.66.20 default.

Docker selects its default platform. The tools inside the container
cross-compile for the VBox's SH4 processor. The first setup downloads
Debian packages and builds the included, pinned musl source.

```sh
make setup
make docker-image OUT=build/stock
make docker-test
make docker-verify OUT=build/stock
make docker-qemu OUT=build/stock
```

Choose a fresh or empty output directory for each build. The output
`build/stock/vbox-usb.img` is a sparse raw disk image with an MBR and one FAT32
partition. Its apparent size is about 1 GiB. Extracted images, original
and patched ext2 files, and the patched ramdisk are also in the output.
The build and replay commands run without network access after setup.

To build and verify just the stock image, you can replace `make setup`
with `make docker-build` and skip `make docker-qemu`. This avoids the SH4
toolchain entirely.

Debian builds and loader replay need a container platform with Debian
packages for the SH4 cross-compiler and QEMU. To select a different
platform, export `DOCKER_DEFAULT_PLATFORM`
to a value supported by your Docker engine and rerun setup. Use the same
setting for all steps. The Make variable `DOCKER_PLATFORM` also sets this
override for Make targets. Neither setting changes the target hardware.

`docker-qemu` runs the real SH4 scanner and FAT routines from the update in
QEMU user mode with simulated block I/O. It checks the script dispatch and
both boot image reads. It does not emulate the complete VBox board or start
the Linux kernel. See [QEMU tools](tools/qemu/README.md).

For a build without containers, Python 3.9+, GNU Make and `debugfs` from e2fsprogs
are required. Use `make image OUT=build/stock`,
`make test` and `make verify OUT=build/stock`. A native SH4 replay also needs a
static SH4 compiler and QEMU user-mode emulator. Run
`make qemu-check OUT=build/stock SH_CC=/path/to/sh4-musl-gcc QEMU_SH4=/path/to/qemu-sh4-static`.

## Debian development image

The default is `ROOTFS=stock`. Select `ROOTFS=debian` for Debian Ports
sid on SH4. With the tuner bridge in the cache, this defaults to VJ 2.66.20.
No kernel compilation or firmware flashing is involved. Run setup once,
then build in a fresh output directory.

```sh
make debian-setup
make debian-tuner  # omit for a plain Debian cache
make docker-image ROOTFS=debian OUT=build-debian
make docker-verify OUT=build-debian
```

The output is `build-debian/vbox-usb.img`. The tuner option persists in
the cache. Choose a separate `DEBIAN_CACHE` for builds without the tuner.
To exercise the bridge with a mock tuner and smoke-test the Debian image,
run the following checks after the gateway build.

```sh
make debian-tuner-test
make system-setup
make system-fetch
make system-smoke ROOTFS=debian OUT=build-debian
```

`debian-setup` downloads and verifies Debian Ports metadata, runs both
debootstrap stages and installs the [standard Linux toolkit](tools/debian/README.md).
For native C/C++ builds, Git and GDB, use `make debian-setup DEBIAN_TOOLKIT=development`.
The toolkit is selected when creating the cache. Existing caches retain their packages.
Setup uses QEMU user emulation inside the Linux container. The setup
container requires SYS_ADMIN and runs without the Docker AppArmor profile
to mount a private binfmt_misc instance inside its own user and mount
namespaces. The Docker engine's kernel must support user namespaces and
per-user-namespace binfmt_misc. A disposable VM is recommended for this
step. The builder needs no USB access.

Setup writes a trusted local `.debian-cache` (override `DEBIAN_CACHE`).
It includes a root-owned archive with the admin account. Reuse it for
offline builds, rerun setup to refresh rolling sid packages, or run
`make debian-grow` to rebuild only the SH4 helper. Each image build needs a
fresh output directory. It extracts the cache as root inside a networkless
container to preserve guest ownership and setuid permissions. The equivalent
native Linux `make image ROOTFS=debian` needs root, the same cache, GNU tar,
coreutils, binutils, Python 3.9+ and e2fsprogs. Package versions are recorded
in `packages.tsv`.

| Make variable | Default | Effect |
| --- | --- | --- |
| `DEBIAN_TOOLKIT` | `standard` | Set to `development` during setup for native build tools |
| `VBOX_HOSTNAME` | `vbox` | Single DNS label sent in DHCP option 12 on eth0 |
| `ROOTFS_SIZE` | `2G` | Initial ext2 size, in MiB (`1536M`) or GiB (`4G`) |
| `GROW_ROOTFS` | `yes` | Set to `no` to leave trailing space unused |

The generated `vbox-usb.img` is about 3 GiB by default. The first partition
keeps the existing FAT32 geometry, scanner script, stock kernel and a
small bootstrap in `MAINSSH/ROOTFS.IMG`. The second partition contains
`rootfs-debian.ext2`. The bootstrap finds it by UUID, checks the disk
layout, mounts it read-write and uses `pivot_root` to start BusyBox init.
The bootstrap and Debian partition must come from the same build.
Do not attach multiple copies of the same image during boot.

**Use a dedicated drive.** Writing this disk image replaces the partition
table. On first boot the bootstrap checks the unmounted ext2 filesystem,
extends only the final partition to the disk end, rereads the partition
table and runs resize2fs before mounting writable. This consumes all
trailing space. Only the generated two-partition MBR layout on 512-byte
logical sectors up to 2 TiB is supported. Remove power only after a clean
shutdown. If growth fails, the marker remains for retry. Power loss during
partition or filesystem writes can still cause data loss. The U-Boot NAND
fallback covers boot-file failures. An error after the kernel starts can
require powering off and removing the stick.

Log in with `ssh admin@vbox` if the DHCP server publishes local DNS, or
use the leased IP. Root SSH is disabled. Start an interactive session.
Enter `admin` for the initial and current password prompts, then choose a
private password. Reconnect if SSH closes the session. If you already changed
the password through the web interface, use that password immediately.
Use the same password for sudo.
The first startup generates an Ed25519 host key on the USB root.
The lease hook configures the default route, DNS, and clock synchronization.
SSH is the only remote shell. No Telnet service starts.
Check the time before using `sudo apt update`. The installed tools include
Python 3, curl, nano, less, strace, iproute2 and network diagnostics.

The image carries all 16 stock modules, loader scripts and companion
firmware. Startup attempts the VJ module sequence only on the matching
stock kernel. It does not start the vendor application or mount NAND
configuration. Driver, tuner, DHCP and APT behavior were tested on one
physical device; other models and networks are not established. The QEMU test
uses a different kernel.
See [system tests](tools/system/README.md) for what it exercises.

With the optional `debian-tuner` step, the partitioned Debian image starts the
tuner service and scans the firmware's DVB-C frequency table on first boot.
Open `https://vbox:8080/` and [verify the device certificate](tools/stapi/README.md#first-login)
before signing in. The gateway supports authenticated rescans, browser playback,
an M3U playlist and VLC UDP output. It streams one channel at a time.
For quicker HTTPS switches, [Fast VLC login](tools/stapi/README.md#channels-and-playback)
provides a temporary playback password tied to your web session.
H.264/AAC can play in compatible browsers. For MPEG-2 or MP2, use an external
player or supply the [optional decoder](tools/stapi/README.md#browser-software-decoder).
See the [TV gateway guide](tools/stapi/README.md) for scans and device management.

## File-backed Debian on an existing FAT32 volume

Use `ROOTFS=debian-file` for a trial on a drive that must keep its current
partition table. The image is a fixed-size ext2 file. Growth is disabled
and a request for `GROW_ROOTFS=yes` fails. Valid output sizes range from
`1024M` through `4095M` because FAT32 limits individual files to less
than 4 GiB. Keep the default `2G` unless more space is needed.

```sh
# This profile cannot use a cache containing the optional tuner bridge.
make debian-setup DEBIAN_CACHE=.debian-file-cache
make docker-image ROOTFS=debian-file DEBIAN_CACHE=.debian-file-cache OUT=build/trial
make docker-verify OUT=build/trial
make docker-qemu OUT=build/trial
make system-setup
sh tools/system/file-kernel.sh build/system
make system-smoke ROOTFS=debian-file OUT=build/trial SYSTEM_OUT=build/system
```

The separate R2D test kernel is built once. Skip its build if
`build/system/file-zImage` is already available. See the
[system test details](tools/system/README.md).

**Never write the generated whole-disk fixture to an existing drive.**
`vbox-usb.img` contains an active scanner script for local tests.
`candidate.img` is a separate copy of that script and stays local during
staging. To stage a trial, use a fresh FAT directory named `D` followed
by the first seven uppercase hex digits of `file-root.txt`. Only these
four files belong there. Check sizes and SHA-256 after copying each file,
and publish the marker last.

| Build artifact | FAT filename |
| --- | --- |
| `rootfs-debian.ext2` | `ROOT.EXT` |
| `extracted/kernel.img` | `KERNEL.IMG` |
| `rootfs-bootstrap.img` | `ROOTFS.IMG` |
| `file-root.txt` | `ID.TXT` |

The bootstrap scans the first partition of each SCSI-style disk read-only
and matches the marker, expected length, ext2 magic and UUID. It mounts the
selected volume privately, assigns a free loop device, checks ext2, and
pivots into Debian. The outer FAT filesystem stays under
`/.bootstrap/media` with root-only access. This profile retains the
ramdisk for shutdown. Use `sudo reboot`, `sudo halt` or `sudo poweroff`
inside a booted trial. PID 1 terminates services, pivots back to RAM,
unmounts ext2, detaches the loop, and unmounts FAT before the final reset
or power action. Forced reset, direct power loss and unplugging the drive
while running can damage both filesystems.

Staging leaves the current boot path selected. On a compatible VJ 2.66 setup,
back up any existing scanner outside the USB drive and check your recovery
path. To activate the trial, copy `candidate.img` from the same build to the
FAT root as `script-mainssh_VJ.2.66.img`. Verify the copy and eject safely.
To roll back, shut down, restore the previous scanner or remove the new one
if none existed, then boot again. Never remove a running system's root drive.

## Full-system SH4 test for the stock profile

A QEMU R2D system test uses a separately provided Linux 5.15.18
kernel to mount the generated root filesystem and start a serial shell. This
tests SH4 userspace with a different kernel. It does not boot the stock VBox
kernel or emulate STxH205 hardware, normal VBox startup, tuners or drivers.
Networking is disabled and the guest disk uses a temporary snapshot.

```sh
make system-setup
make system-fetch
make system-smoke OUT=build/stock
make system-boot OUT=build/stock
```

The first command builds the Docker environment. The second downloads the
SH4 test kernel used by QEMU's upstream tests and verifies its SHA-256. The interactive test starts
`/bin/sh` as init and attaches the console to the terminal. Stop QEMU with Ctrl-C. [System test details](tools/system/README.md).

## Boot and recovery

For `stock` and `debian`, write `vbox-usb.img` to an entire dedicated USB
drive at least as large as the image. Verify the write, eject the drive and
insert it into the powered-off VBox before starting it. Allow time for first
boot and check your DHCP leases for the device address.
Writing a whole disk image overwrites the destination drive. Back up any files
on the drive first. This project does not write to physical disks.

This boot script targets the same U-Boot and NAND layout as the tested
VBox. The USB images are checked against generated sizes and CRCs. The NAND
fallback is pinned to the kernel, root-shell ramdisk and shared script
installed on that particular device. If its NAND differs, the fallback
fails closed. Removing the USB drive before powering on allows the device's
original U-Boot path to run. A missing USB root filesystem fell back to NAND
on the tested device; other failure modes and devices remain unverified.

The stock filesystem uses persistent configuration on NAND, including SSH
host keys. The generated startup reuses or creates a persistent RSA key.
The generated stock image and root SSH login were tested on one device.
Root password authentication is intentionally enabled with a public password.
Use it only on an isolated trusted network.
