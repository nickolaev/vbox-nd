# Project history

This independent project began as an investigation of USB boot on a VBox
XTi 34xx running VJ 2.66. It grew from a stock-kernel rescue and development
image into a Debian SH4 image with a writable, self-expanding root filesystem,
swap, networking and development tools. Later work explored the vendor tuner
interface, added DVB-C scanning and HTTP transport-stream delivery, and built
a small browser interface. The browser experiments added direct H.264/AAC and
software-decoded MPEG-2/MP2 playback without re-encoding.

These observations do not establish support for every hardware variant or
channel. The separate modern-kernel work was an offline research experiment,
not a bootable kernel. QEMU tests use a different kernel and do not emulate
the VBox tuners.

The public Git history begins with a curated snapshot of the image builder and
TV gateway. It does not reproduce the original development commits or their
commit IDs. Earlier research, trial reports and device-specific records are not
included. The public snapshot also excludes firmware-derived files and the
third-party decoder binaries whose corresponding source was not established.
See [release and provenance notes](RELEASE.md) for the source references and
distribution boundaries.

Start with the [README](README.md) and [TV gateway guide](tools/stapi/README.md).
