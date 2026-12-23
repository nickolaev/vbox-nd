"""Validate and atomically publish DVB-C channel catalogues."""
import json
import os
import tempfile


def load_channels(path):
    channels = {}
    try:
        source = open(path, encoding="utf-8")
    except FileNotFoundError:
        return channels
    with source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            frequency, sid = row["frequency_khz"], row["service_id"]
            pids = row.get("pids", [])
            modulation = row.get("modulation", 6)
            symbol_rate = row.get("symbol_rate", 6900)
            if (type(frequency) is not int or not 50000 <= frequency <= 862000
                    or type(sid) is not int or not 1 <= sid <= 65535
                    or not isinstance(pids, list) or not 1 <= len(pids) <= 24 or len(set(pids)) != len(pids)
                    or any(type(p) is not int or not 0 <= p < 8191 for p in pids)
                    or modulation not in (4, 6) or type(symbol_rate) is not int
                    or not 1000 <= symbol_rate <= 7500):
                raise ValueError("invalid channel entry")
            key = f"{frequency}/{sid}"
            if key in channels:
                raise ValueError(f"duplicate service {key}")
            channels[key] = row
    return channels


def publish(source, destination, complete):
    """Keep good data if the scan was interrupted or found no usable services."""
    with tempfile.NamedTemporaryFile(mode="w", dir=destination.parent, delete=False) as tmp:
        try:
            for line in source:
                row = json.loads(line)
                if "pids" in row:
                    tmp.write(json.dumps(row) + "\n")
            tmp.flush()
            usable = bool(load_channels(tmp.name))
            if usable and (complete or not destination.stat().st_size):
                os.fsync(tmp.fileno())
                os.replace(tmp.name, destination)
            return usable
        finally:
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)


def playlist(channels, base_url):
    lines = ["#EXTM3U"]
    for key, row in channels.items():
        name = " ".join(str(row.get("name") or row["service_id"]).splitlines())
        lines.extend([f"#EXTINF:-1,{name}", f"{base_url}/stream/{key}"])
    return ("\n".join(lines) + "\n").encode()
