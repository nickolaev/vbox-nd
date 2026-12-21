#!/bin/sh
# Cross-build an isolated synthetic peer and run the actual SH4 client against it.
set -eu
cd "$(dirname "$0")/../.."
cache=${DEBIAN_CACHE:-.debian-cache}/rootfs.tar
test -f "$cache" || { echo "Missing $cache. Run make debian-setup first." >&2; exit 1; }
cache=$(cd "$(dirname "$cache")" && pwd -P)/rootfs.tar
mkdir -p "$PWD/build"
scratch=$(mktemp -d "$PWD/build/stapi-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
user=$(id -u):$(id -g)
docker run --rm --network none --user "$user" \
    -v "$PWD/tools/stapi:/src:ro" -v "$scratch:/test" -w /test vbox-nd-qemu:local sh -ec '
sh4-linux-gnu-gcc -std=gnu11 -Wall -Wextra -Werror -O0 -rdynamic /src/bridge.c -ldl -pthread -o bridge
sh4-linux-gnu-gcc -shared -fPIC -Wall -Wextra -Werror -O0 /src/mock.c -o libAdptseLib.so
ln -sf libAdptseLib.so libics.so
ln -sf libAdptseLib.so libmme.so
'
docker run --rm --network none --user "$user" \
    -v "$scratch:/test" -v "$cache:/sid.tar:ro" -w /test vbox-nd-debian sh -ec '
mkdir lib
tar -xf /sid.tar --no-same-owner --strip-components=4 -C lib \
    ./usr/lib/sh4-linux-gnu/ld-linux.so.2 ./usr/lib/sh4-linux-gnu/libc.so.6
run() { timeout -k 1 8 qemu-sh4-static ./lib/ld-linux.so.2 --library-path ./lib ./bridge "$@"; }
run probe
run boards
test "$(run tune 1 498000)" = "{\"tuner\":1,\"frequency_khz\":498000,\"locked\":true}"
run capture 1 498000 1 0 17 >sample
test "$(wc -c <sample)" = 376
BAD_SYNC=1 run capture 1 498000 1 0 17 >broken && exit 1 || test $? = 1
test "$(wc -c <broken)" = 188
run capture 1 498000 1 8192 && exit 1 || test $? = 2
run capture 1 498000 1 0 0 && exit 1 || test $? = 2
run tune 2 482000 && exit 1 || test $? = 2
echo PASS
'
