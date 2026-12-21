# SH4 loader replay

From the repository root, build the QEMU tool image and run the replay:

```sh
make qemu-setup
make docker-qemu UPDATE=/absolute/path/to/update.ub OUT=build/stock
```

The image uses Debian's `gcc-sh4-linux-gnu` and `qemu-user` packages for
the selected container platform. It builds an SH4 musl compiler from the vendored
`vendor/musl-1.2.5.tar.gz`. The archive is from
[the musl 1.2.5 release](https://musl.libc.org/releases/musl-1.2.5.tar.gz)
and is checked against SHA-256
`a9a118bbe84d8764da0ea0d28b3ab3fae8477fc7e4085d90102b8596fc7c75e4`.
Its license is included as `COPYRIGHT` in the archive.
Docker image setup downloads Debian packages. The replay runs without network.

Alternatively, supply an existing static SH4 musl compiler and QEMU:

```sh
SH_CC=/path/to/sh4-musl-gcc QEMU_SH4=/path/to/qemu-sh4-static \
  sh tools/qemu/check.sh /absolute/path/to/update.ub /absolute/path/to/build
```

The loader is extracted from the update and verified against its known
SHA-256. The scanner test stops at the script interpreter entry point.
The FAT tests compare both loaded images against the generated files. USB
enumeration, block transport, the interpreter and kernel handoff are
simulated or excluded. This is QEMU user-mode execution of selected U-Boot
functions. It does not emulate the whole VBox or boot Linux.
