#!/bin/sh
set -eu
cd "$(dirname "$0")"
# Reserve the tuner for the entire scan, including gaps between frequencies.
[ -c /dev/stapi/stfrontend_ioctl ] || { echo failed >first-scan.status; exit 1; }
marker=/run/vbox-stapi-scanning
(set -C; : > "$marker") 2>/dev/null || { echo 'A scan is already running' >&2; exit 1; }
trap 'rm -f "$marker"' EXIT
trap 'exit 1' HUP INT TERM
echo scanning >first-scan.status
if python3 -u scan.py 0 --table DvbcChannelTable.lst >services.pending 2>full-scan.log; then
    status=complete
else
    status=partial
fi
if ! python3 publish-scan.py services.pending services.next; then
    echo failed >first-scan.status
    exit 1
fi
if [ "$status" = complete ] || [ ! -s services.jsonl ]; then
    mv -f services.next services.jsonl
else
    rm -f services.next
fi
echo "$status" >first-scan.status
