# Debian package profiles

Both Debian disk layouts use a Debian Ports SH4 minbase system. Select
packages when preparing the cache. Use the same cache directory for later
image builds.

```sh
make debian-setup
make debian-setup DEBIAN_TOOLKIT=development DEBIAN_CACHE=build/development-cache
```

The default **standard** profile installs [packages](packages) with APT
recommendations disabled. The following tools supplement minbase.

| Task | Tools and rationale |
| --- | --- |
| Boot and storage | Static BusyBox supplies init and DHCP. Keep kmod for the vendor drivers, util-linux for mounts and swap, and e2fsprogs for ext2. |
| Access and updates | OpenSSH, sudo, passwd, PAM and libcrypt share the system account. OpenSSL, CA certificates and the Ports keyring support TLS and signed package updates. |
| Networking | iproute2 supplies ip and ss. The DHCP lease hook uses ifconfig from net-tools. Keep ping, ethtool and curl for diagnostics and downloads. |
| Maintenance | less, nano, file and Python 3 cover inspection, editing, scripting and the optional TV service. |
| Diagnostics | procps, psmisc, lsof, strace and usbutils cover processes, open files, system calls and USB devices. |

The **development** profile adds [packages-dev](packages-dev) for native
C/C++ builds, Make, Git, pkg-config, binary inspection and debugging. The
host builds the optional tuner bridge, so running it needs no guest compiler.
Use `curl -fLO URL` for downloads or install wget separately.

Changing the profile requires rerunning setup. An older cache still includes
its original tools. Check the image output's `packages.tsv` for the actual
versions including dependencies. Keep separate caches for separate profiles.

## First login

Image assembly expires the initial admin password once by setting the last
change date in `/etc/shadow` to zero, including when using an old cache.
Boot never resets this field. On an isolated network, run `ssh admin@vbox`
with an interactive terminal. Enter `admin` for the initial and current
password prompts, set a private password and reconnect if SSH disconnects.
The tuner web login shares this account. A completed password change there
also satisfies SSH. Use the new password for sudo.
