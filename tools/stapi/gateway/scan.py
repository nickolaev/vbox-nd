#!/usr/bin/env python3
"""Discover cable services on explicit QAM256, 6900 ksym/s multiplexes."""
import argparse
import json
import os
from pathlib import Path
from . import RUNTIME
import subprocess
import sys


def word(data, i):
    return (data[i] << 8) | data[i + 1]


def valid_crc(section):
    crc = 0xffffffff
    for byte in section:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    return crc == 0


def tables(data):
    """Assemble current PSI sections, discarding incomplete or damaged data."""
    buffers, last = {}, {}
    for i in range(0, len(data) - 187, 188):
        packet = data[i:i+188]
        pid = word(packet, 1) & 8191
        if packet[0] != 0x47 or packet[1] & 128 or packet[3] & 192:
            buffers.pop(pid, None)
            continue
        if not packet[3] & 16:
            continue
        cc = packet[3] & 15
        if pid in last and cc != (last[pid] + 1) % 16:
            buffers.pop(pid, None)
        last[pid] = cc
        payload = packet[5 + packet[4]:] if packet[3] & 32 else packet[4:]
        if not payload:
            continue
        parts = [(False, payload)]
        if packet[1] & 64:
            start = 1 + payload[0]
            parts = [(False, payload[1:start]), (True, payload[start:])]
        for new, block in parts:
            if new:
                buffers[pid] = bytearray()
            if pid not in buffers:
                continue
            buf = buffers[pid]
            buf.extend(block)
            while len(buf) >= 3:
                size = 3 + (word(buf, 1) & 4095)
                if buf[0] == 255 or not 12 <= size <= 1024:
                    buf.clear()
                    break
                if len(buf) < size:
                    break
                section = bytes(buf[:size])
                del buf[:size]
                if section[5] & 1 and valid_crc(section):
                    yield pid, section[:-4]


def service_names(sdt):
    pos = 11
    while pos + 5 <= len(sdt):
        sid = word(sdt, pos)
        end = pos + 5 + (word(sdt, pos + 3) & 4095)
        if end > len(sdt):
            return
        pos += 5
        while pos + 2 <= end:
            tag, length = sdt[pos:pos+2]
            desc = sdt[pos+2:pos+2+length]
            pos += 2 + length
            if pos > end or tag != 0x48 or len(desc) < 3:
                continue
            offset = 2 + desc[1]
            if offset < length and offset + 1 + desc[offset] <= length:
                raw = desc[offset+1:offset+1+desc[offset]]
                # EN 300 468 Annex A selectors seen on cable, plus UTF-8.
                codec = {b"\x01": "iso8859-5", b"\x05": "iso8859-9", b"\x15": "utf8"}.get(raw[:1])
                yield sid, (raw[1:].decode(codec, "replace") if codec
                            else raw.decode("ascii", "replace"))
        pos = end


def program_map(section):
    if len(section) < 12:
        return None
    pos = 12 + (word(section, 10) & 4095)
    streams = []
    while pos + 5 <= len(section):
        streams.append({"pid": word(section, pos + 1) & 8191, "type": section[pos]})
        pos += 5 + (word(section, pos + 3) & 4095)
    if pos == len(section):
        return word(section, 8) & 8191, streams
    return None


def scan(tuner, khz, modulation=6, rate=6900):
    env = dict(os.environ, STAPI_MODULATION=str(modulation), STAPI_SYMBOL_RATE=str(rate))
    def capture(pids):
        command = [str(RUNTIME / "run"), "capture", str(tuner),
                   str(khz), "5", "0", "17", *map(str, pids)]
        return subprocess.check_output(["timeout", "--foreground", "-k", "8", "50", *command], env=env)

    programs, names, maps = {}, {}, {}
    for pid, section in tables(capture([])):
        if pid == 0 and section[0] == 0:
            for i in range(8, len(section) - 3, 4):
                service = word(section, i)
                if service:
                    programs[service] = word(section, i + 2) & 8191
        elif pid == 17 and section[0] == 0x42:
            names.update(service_names(section))
    if not programs:
        raise ValueError("no valid PAT services")
    pids = sorted(set(programs.values()))
    if pids[0] < 2 or 17 in pids or pids[-1] >= 8191:
        raise ValueError("invalid PMT PID")
    for start in range(0, len(pids), 22):
        for pid, section in tables(capture(pids[start:start+22])):
            sid = word(section, 3)
            if pid == 17 and section[0] == 0x42:
                names.update(service_names(section))
            if section[0] == 2 and programs.get(sid) == pid:
                parsed = program_map(section)
                if parsed:
                    maps[sid] = parsed
    for sid, pid in sorted(programs.items()):
        service = dict(frequency_khz=khz, modulation=modulation, symbol_rate=rate,
                       service_id=sid, name=names.get(sid), pmt_pid=pid)
        if sid in maps:
            pcr, streams = maps[sid]
            selected = {0, 17, pid, pcr, *(item["pid"] for item in streams)}
            service.update(pcr_pid=pcr, streams=streams, pids=sorted(selected - {8191}))
        yield service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tuner", type=int, choices=[0, 1])
    parser.add_argument("khz", type=int, nargs="*")
    parser.add_argument("--table", type=Path, help="stock DVB-C table (channel frequency modulation symbol-rate)")
    args = parser.parse_args()
    if not args.khz and not args.table:
        parser.error("provide frequencies or --table")
    frequencies = [(freq, 6, 6900) for freq in args.khz]
    unsupported = []
    if args.table:
        try:
            for line_number, line in enumerate(args.table.read_text().splitlines(), 1):
                fields = line.split("#", 1)[0].split()
                if not fields:
                    continue
                if len(fields) != 4:
                    raise ValueError(f"line {line_number}: expected four fields")
                _, freq, modulation, rate = map(int, fields)
                if not freq:
                    continue
                if not 50000 <= freq <= 862000 or modulation not in (4, 6) or not 1000 <= rate <= 7500:
                    unsupported.append((freq, modulation, rate))
                elif (freq, modulation, rate) not in frequencies:
                    frequencies.append((freq, modulation, rate))
        except (OSError, ValueError) as exc:
            parser.error(f"table: {exc}")
    failed = False
    for freq, modulation, rate in unsupported:
        print(f"{freq} kHz: unsupported modulation {modulation}, symbol rate {rate}", file=sys.stderr)
    if unsupported:
        failed = True
    for khz, modulation, rate in frequencies:
        try:
            env = dict(os.environ, STAPI_MODULATION=str(modulation), STAPI_SYMBOL_RATE=str(rate))
            if args.table:
                command = [str(RUNTIME / "run"), "tune", str(args.tuner), str(khz)]
                result = json.loads(subprocess.check_output(["timeout", "--foreground", "-k", "8", "50", *command], env=env))
                if not result.get("locked"):
                    print(f"{khz} kHz: no lock", file=sys.stderr)
                    continue
            for row in scan(args.tuner, khz, modulation, rate):
                print(json.dumps(row), flush=True)
                if "pids" not in row:
                    failed = True
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"{khz} kHz: {exc}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
