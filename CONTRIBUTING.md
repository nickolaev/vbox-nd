# Contributing

Please describe the affected hardware model, firmware version, build profile,
expected behavior and relevant test results. Use the existing tests where
possible, and clearly distinguish tests with QEMU from physical-device tests.
See [README](README.md) for the build and [release notes](RELEASE.md) for the
boundaries around vendor material.

Do not submit vendor updates, extracted firmware, kernel modules, shared
libraries, recordings, generated disk images, device credentials, host keys,
or private network and hardware identifiers. Redact logs before sharing them.
Contributions to project-original files are under the license in
[LICENSING.md](LICENSING.md); preserve existing third-party notices and identify
the source, version and license of any new third-party content.

Run `make test` from the repository root with Python 3.9 or later. A C
compiler, e2fsprogs, OpenSSL and Node.js enable filesystem, HTTPS and player
tests. The network tests use loopback. To include real Debian password changes
in an isolated, disposable container, run `make debian-builder` followed by
`VBOX_TEST_PAM=1 make test`.
GitHub Actions runs the suite and cross-compiles both SH4 helpers on two
runner architectures without downloading firmware. Let Docker select the
build platform. Keep host-specific tools out of the default build steps.
Run `make debian-tuner-test` to test the SH4 bridge with a simulated tuner.
It uses the cached SH4 libc after Debian setup or the cross-toolchain runtime
after `make qemu-setup`. See the [release checks](RELEASE.md) before publishing.
