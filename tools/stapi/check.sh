#!/bin/sh
# Cross-build an isolated synthetic peer and run the actual SH4 client against it.
set -eu
if [ "${1:-}" = --guest ]; then
    run() {
        live=no
        if [ "$1" = live ]; then live=yes; fi
        buffered=no
        if [ "$1" = buffered ]; then buffered=yes; fi
        if [ -f ./lib/ld-linux.so.2 ]; then
            set -- qemu-sh4-static ./lib/ld-linux.so.2 --library-path ./lib ./bridge "$@"
        else
            set -- qemu-sh4 -L /usr/sh4-linux-gnu ./bridge "$@"
        fi
        if [ "$live" = yes ]; then
            python3 /src/check_live.py "$@"
        elif [ "$buffered" = yes ]; then
            python3 /src/check_buffered.py "$@"
        else
            timeout --preserve-status -k 2 "${limit:-8}" "$@"
        fi
    }
    expect_failure() {
        expected=$1
        shift
        if run "$@"; then exit 1; else test "$?" = "$expected"; fi
    }
    for version in 2.66 2.66.20; do
        test "$(run abi)" = 'VJ.2.66,VJ.2.66.20'
        ln -sf "libAdptseLib.$version.so" libAdptseLib.so
        echo "Testing VJ $version mock"
        test "$(run probe)" = '{"frontend":"test-fe","transport":"test-pti","sdk":"test-sdk"}'
        test "$(run boards)" = '{"boards":2,"board_type":"3452","tuners":2}'
        test "$(run tune 1 498000)" = '{"tuner":1,"frequency_khz":498000,"locked":true}'
        run capture 1 498000 1 0 17 >sample
        test "$(wc -c <sample)" = 376
        BAD_SYNC=1 expect_failure 1 capture 1 498000 1 0 17 >broken
        test "$(wc -c <broken)" = 188
        expect_failure 2 capture 1 498000 1 8192
        expect_failure 2 capture 1 498000 1 0 0
        expect_failure 2 tune 2 482000
        # Interrupted one-shot captures must still clean up the SDK.
        limit=2 expect_failure 1 capture 1 498000 0 0 17 >live 2>shutdown
        cmp live sample
        grep -qx 'term 0xff0000' shutdown
        run tune 1 498000 >/dev/null
        run live
        run buffered
        if [ -f ./lib/ld-linux.so.2 ]; then
            timeout -k 2 8 qemu-sh4-static ./lib/ld-linux.so.2 --library-path ./lib ./check_tuner_lifecycle
        else
            timeout -k 2 8 qemu-sh4 -L /usr/sh4-linux-gnu ./check_tuner_lifecycle
        fi
        # Errors remain fatal and must reach SDK termination. The mock asserts
        # version-specific stop/close ordering, including partial starts.
        for failure in MOCK_START_FAIL MOCK_START_INACTIVE MOCK_STOP_FAIL MOCK_CLOSE_FAIL; do
            export "$failure=1"
            expect_failure 1 capture 1 498000 1 0 17 >failure-data 2>failure-log
            grep -qx 'term 0xff0000' failure-log
            unset "$failure"
        done
        echo "PASS VJ $version"
    done
    echo PASS
    exit 0
fi
cd "$(dirname "$0")/../.."
cache=${DEBIAN_CACHE:-.debian-cache}/rootfs.tar
mkdir -p "$PWD/build"
scratch=$(mktemp -d "$PWD/build/stapi-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
guest() {
    docker run --rm --network none --user "$(id -u):$(id -g)" \
        -v "$PWD/tools/stapi:/src:ro" -v "$scratch:/test" -w /test "$@"
}
guest vbox-nd-qemu:local make -C /src OUT=/test mock
guest vbox-nd-qemu:local sh4-linux-gnu-gcc -std=gnu11 -Wall -Wextra -Werror \
    -rdynamic /src/check_tuner_lifecycle.c tuner.o capture.o -ldl -pthread \
    -o check_tuner_lifecycle
if [ ! -f "$cache" ]; then
    echo "Missing $cache. Testing with the cross-toolchain runtime only." >&2
    guest vbox-nd-qemu:local sh /src/check.sh --guest
    exit 0
fi
cache=$(cd "$(dirname "$cache")" && pwd -P)/rootfs.tar
guest -v "$cache:/sid.tar:ro" vbox-nd-debian sh -ec '
mkdir lib
tar -xf /sid.tar --no-same-owner --strip-components=4 -C lib \
    ./usr/lib/sh4-linux-gnu/ld-linux.so.2 ./usr/lib/sh4-linux-gnu/libc.so.6
exec sh /src/check.sh --guest
'
