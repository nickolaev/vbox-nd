#!/usr/bin/env python3
"""Publish complete, validated service records from a scan."""
import json
import os
import sys
import tempfile

import service

source, destination = sys.argv[1:]
directory = os.path.dirname(os.path.abspath(destination))
with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
    temporary = tmp.name
    try:
        seen = set()
        with open(source, encoding="utf-8") as data:
            for line in data:
                row = json.loads(line)
                if "pids" not in row:
                    continue
                key = (row["frequency_khz"], row["service_id"])
                if key in seen:
                    raise ValueError(f"duplicate service {key}")
                seen.add(key)
                tmp.write(json.dumps(row) + "\n")
        tmp.flush()
        service.load_channels(temporary)
        os.fchmod(tmp.fileno(), 0o644)
        os.fsync(tmp.fileno())
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
