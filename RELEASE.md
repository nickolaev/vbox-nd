# Release and provenance notes

This is an experimental independent project, not a VBox Communications
product. It is not ready to be represented as production firmware. It is
tested on one device; USB boot and fallback behavior may differ on others.
Image writing destroys the destination disk. Default accounts and Telnet are
intended for isolated development networks only.

## Firmware boundary

The repository does not ship the original update, the recovered stock kernel
configuration, extracted vendor binaries, modules or firmware, or generated
disk images. Users obtain the full VJ 2.66 update themselves and build locally;
see [README](README.md). Generated images and extraction directories do contain
vendor material. Do not attach them to public releases or commit them without
establishing distribution rights. The `.gitignore` is a convenience, not a
security boundary: check every staged file and all reachable history.
Run `python3 scripts/check_public_history.py` as an additional screening step.
It looks for common filenames and binary signatures in reachable Git objects;
it cannot detect every artifact, private datum or license issue.

## Third-party materials

* [mpegts.js 1.8.2](https://www.npmjs.com/package/mpegts.js/v/1.8.2) is included
  with its [Apache-2.0 license](tools/stapi/web/mpegts.LICENSE), [bundler notice](tools/stapi/web/mpegts.js.LICENSE.txt)
  and [MIT notices](tools/stapi/web/mpegts.dependencies.LICENSE) for
  es6-promise 4.2.8 and events 3.3.0.
* The libmedia AVPlayer / FFmpeg WebAssembly binaries used in the experiments
  are omitted. Their precise corresponding source is unresolved; see
  [browser software decoder](tools/stapi/README.md#browser-software-decoder).
* Earlier kernel research used GPL-marked sources, including
  [Duckbox Linux 2.6.32.71](https://github.com/Duckbox-Developers/linux-sh4-2.6.32.71/tree/3ec500f4212f9e4b4d2537c8be5ea32ebf68c43b)
  and a [Linux 3.4.100 candidate](https://github.com/redblue-pkt/linux-sh4-3.4.100/tree/a46936e8c143d6fb1299cca5dcfb35b19e477ada).
  These research snapshots are not included in the public Git history. Neither
  source has been proven to match the installed vendor kernel.
* The [SH4 replay toolchain](tools/qemu/README.md) includes the upstream musl
  1.2.5 source archive with its COPYRIGHT file. Debian packages, QEMU and the
  separate Linux test kernel are obtained during setup.

## Before making a release

Run `make test` and `python3 scripts/check_public_history.py` from a full clone.
Review the Git identities and tracked files, including third-party notices.
Build and verify the images locally with your own firmware. Publish only the
reviewed source commit. Leave the firmware, caches and USB images off GitHub.
