#!/bin/sh
# BusyBox init runs this once after device startup; retry failures next boot.
set -u
cd /home/admin/stapi-lab || exit 1
[ ! -e first-scan.complete ] || exit 0
if [ ! -c /dev/stapi/stfrontend_ioctl ]; then
    echo failed > first-scan.status
    echo 'STAPI frontend device is unavailable' > first-scan.log
    exit 1
fi
marker=/run/vbox-stapi-scanning
: > "$marker" || exit 1
trap 'rm -f "$marker"' EXIT
trap 'exit 1' HUP INT TERM
echo scanning > first-scan.status
if python3 -u scan.py 0 --table DvbcChannelTable.lst >services.pending 2>first-scan.log; then
    status=complete
else
    status=partial
fi
# Validate every candidate even when keeping an existing catalogue.
python3 publish-scan.py services.pending services.next || {
    echo failed > first-scan.status
    exit 1
}
usable=no
[ ! -s services.next ] || usable=yes
# Keep a previously usable catalogue on an unsuccessful retry.
if [ "$status" = complete ] || [ ! -s services.jsonl ]; then
    mv -f services.next services.jsonl || exit 1
else
    rm -f services.next
fi
echo "$status" > first-scan.status
if [ "$status" = complete ] || [ "$usable" = yes ]; then
    touch first-scan.complete
fi
