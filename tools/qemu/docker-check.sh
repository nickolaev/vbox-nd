#!/bin/sh
# Use a dedicated project-owned image. Arguments are firmware and build directory.
set -eu
[ "$#" -eq 2 ] || { echo "usage: $0 UPDATE BUILD_DIR" >&2; exit 2; }
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
update=$(cd -- "$(dirname -- "$1")" && pwd)/$(basename -- "$1")
build=$(CDPATH='' cd -- "$2" && pwd)
docker run --rm --network none \
    --user "$(id -u):$(id -g)" -v "$repo:/work:ro" \
    -v "$update:/input/update.ub:ro" -v "$build:/output" \
    vbox-nd-qemu:local sh /work/tools/qemu/check.sh /input/update.ub /output
