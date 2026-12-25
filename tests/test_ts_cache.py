"""Exercise the portable transport cache without the vendor SDK."""

import ctypes as C
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "tools" / "stapi"
TS = 188


def section(body):
    crc = 0xffffffff
    for byte in body:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    return body + crc.to_bytes(4, "big")


def packet(pid, cc, body, start=True):
    # Stuff in the adaptation field, not in the elementary payload.
    padding = 183 - len(body)
    assert padding > 0
    return (bytes([0x47, (pid >> 8) | (0x40 if start else 0), pid & 255,
                   0x30 | cc, padding, 0]) + bytes([255]) * (padding - 1) + body)


def pes(body):
    return b"\x00\x00\x01\xe0\x00\x00\x80\x00\x00" + body


class Program(C.Structure):
    _fields_ = [(name, C.c_uint32) for name in
                ("sid", "pmt_pid", "pcr_pid", "video_pid", "video_type", "count")] + [
                    ("pids", C.c_uint32 * 24)]


class CacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        lib = Path(cls.temp.name) / "cache.so"
        clock = Path(cls.temp.name) / "clock.c"
        clock.write_text("""
#include <time.h>
#include <stdint.h>
static uint64_t now;
void cache_test_time(uint64_t ms) { now = ms; }
int cache_test_clock_gettime(clockid_t clock, struct timespec *ts)
{
    (void)clock;
    ts->tv_sec = now / 1000;
    ts->tv_nsec = (now % 1000) * 1000000;
    return 0;
}
""")
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-Dclock_gettime=cache_test_clock_gettime", "-shared", "-fPIC",
                        str(ROOT / "ts_cache.c"), str(clock), "-o", str(lib)], check=True)
        cls.lib = C.CDLL(str(lib))
        cls.lib.cache_test_time.argtypes = [C.c_uint64]
        cls.lib.ts_cache_create.argtypes = [C.POINTER(Program)]
        cls.lib.ts_cache_create.restype = C.c_void_p
        cls.lib.ts_cache_destroy.argtypes = [C.c_void_p]
        cls.lib.ts_cache_push.argtypes = [C.c_void_p, C.c_char_p]
        cls.lib.ts_cache_push_at.argtypes = [C.c_void_p, C.c_char_p, C.c_uint64]
        cls.lib.ts_cache_begin.argtypes = [C.c_void_p, C.POINTER(C.c_uint64),
                                          C.c_void_p, C.POINTER(C.c_size_t)]
        cls.lib.ts_cache_begin.restype = C.c_int
        cls.lib.ts_cache_begin_audio.argtypes = [C.c_void_p, C.c_uint, C.POINTER(C.c_uint64), C.POINTER(C.c_uint64), C.c_void_p, C.POINTER(C.c_size_t)]
        cls.lib.ts_cache_begin_audio.restype = C.c_int
        cls.lib.ts_cache_read_filtered.argtypes = [C.c_void_p, C.POINTER(C.c_uint64), C.c_uint64, C.c_uint, C.c_int, C.c_void_p, C.c_size_t]
        cls.lib.ts_cache_read_filtered.restype = C.c_size_t
        cls.lib.ts_cache_queued.argtypes = [C.c_void_p, C.c_uint64]
        cls.lib.ts_cache_queued.restype = C.c_size_t
        cls.lib.ts_cache_read.argtypes = [C.c_void_p, C.POINTER(C.c_uint64),
                                         C.c_void_p, C.c_size_t]
        cls.lib.ts_cache_read.restype = C.c_size_t

    def setup_cache(self, codec, pmt=True):
        self.lib.cache_test_time(1000)
        self.cache = self.lib.ts_cache_create(C.byref(Program(5, 100, 200, 200, codec,
                                                        4, (C.c_uint32 * 24)(0, 100, 200, 201))))
        self.assertTrue(self.cache)
        self.addCleanup(self.lib.ts_cache_destroy, self.cache)
        self.push(packet(0, 0, b"\0"))
        self.pmt = section(bytes([2, 0xb0, 18, 0, 5, 0xc1, 0, 0,
                                 0xe0, 200, 0xf0, 0, codec, 0xe0, 200, 0xf0, 0]))
        if pmt:
            self.push(packet(100, 0, b"\0" + self.pmt))
        self.push(bytes([0x47, 0, 200, 0x20, 183, 0x10]) + bytes(6) + bytes([255]) * 176)

    def push(self, data):
        self.assertEqual(len(data), TS)
        self.lib.ts_cache_push(self.cache, data)

    def begin(self):
        cursor = C.c_uint64()
        prefix = C.create_string_buffer(8 * TS)
        size = C.c_size_t()
        result = self.lib.ts_cache_begin(self.cache, C.byref(cursor), prefix, C.byref(size))
        return result, cursor, prefix.raw[:size.value]

    def test_audio_snapshot_preserves_each_pid_and_excludes_duplicates(self):
        self.setup_cache(27)
        self.push(packet(200, 0, pes(b"\0\0\1\x67a\0\0\1\x68b\0\0\1\x65c")))
        audio1 = packet(201, 0, b"audio one")
        self.push(audio1)
        self.push(packet(200, 1, pes(b"\0\0\1\x41next")))
        audio2 = packet(201, 1, b"audio two")
        self.push(audio2)
        start, end = C.c_uint64(), C.c_uint64()
        prefix, size = C.create_string_buffer(8 * TS), C.c_size_t()
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 201, C.byref(start), C.byref(end), prefix, C.byref(size)), 1)
        out = C.create_string_buffer(16 * TS)
        cur = C.c_uint64(start.value)
        count = self.lib.ts_cache_read_filtered(self.cache, C.byref(cur), end.value, 201, 1, out, len(out))
        self.assertEqual(out.raw[:count], audio1 + audio2)
        cur = C.c_uint64(start.value)
        count = self.lib.ts_cache_read_filtered(self.cache, C.byref(cur), end.value, 201, 0, out, len(out))
        packets = [out.raw[i:i+TS] for i in range(0, count, TS)]
        self.assertTrue(packets)
        self.assertTrue(all((((p[1] & 31) << 8) | p[2]) != 201 for p in packets))
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 200, C.byref(start), C.byref(end), prefix, C.byref(size)), -1)
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 202, C.byref(start), C.byref(end), prefix, C.byref(size)), -1)

    def test_audio_snapshot_missing_audio_and_eviction(self):
        self.setup_cache(27)
        self.push(packet(200, 0, pes(b"\0\0\1\x67a\0\0\1\x68b\0\0\1\x65c")))
        self.push(packet(200, 1, pes(b"\0\0\1\x41next")))
        start, end = C.c_uint64(), C.c_uint64()
        prefix, size = C.create_string_buffer(8 * TS), C.c_size_t()
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 201, C.byref(start), C.byref(end), prefix, C.byref(size)), 1)
        cur, out = C.c_uint64(start.value), C.create_string_buffer(8 * TS)
        self.assertEqual(self.lib.ts_cache_read_filtered(self.cache, C.byref(cur), end.value, 201, 1, out, len(out)), 0)
        self.assertEqual(cur.value, end.value)
        for i in range(45000):
            self.push(packet(201, i & 15, b"a"))
        cur.value = start.value
        self.assertEqual(self.lib.ts_cache_read_filtered(self.cache, C.byref(cur), end.value, 201, 1, out, len(out)), C.c_size_t(-1).value)

    def test_audio_snapshot_is_bounded_and_invalidated_on_gap(self):
        self.setup_cache(27)
        self.push(packet(200, 0, pes(b"\0\0\1\x67a\0\0\1\x68b\0\0\1\x65c")))
        self.push(packet(200, 1, pes(b"\0\0\1\x41next")))
        for i in range(26000):
            self.push(packet(201, i & 15, b"a"))
        start, end = C.c_uint64(), C.c_uint64()
        prefix, size = C.create_string_buffer(8 * TS), C.c_size_t()
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 201, C.byref(start), C.byref(end), prefix, C.byref(size)), 1)
        self.assertEqual(end.value - start.value, 24576)
        self.push(packet(201, 1, b"gap"))
        self.assertEqual(self.lib.ts_cache_begin_audio(self.cache, 201, C.byref(start), C.byref(end), prefix, C.byref(size)), 0)

    def audio_begin(self, pid=201):
        start, end = C.c_uint64(), C.c_uint64()
        prefix, size = C.create_string_buffer(8 * TS), C.c_size_t()
        result = self.lib.ts_cache_begin_audio(self.cache, pid, C.byref(start), C.byref(end), prefix, C.byref(size))
        return result, start.value, end.value

    def timed_h264_key(self, when, cc):
        self.lib.cache_test_time(when)
        self.push(bytes([0x47, 0, 200, 0x20 | (cc & 15), 183, 0x10]) + bytes(6) + bytes([255]) * 176)
        self.push(packet(200, cc & 15, pes(b"\0\0\1\x67a\0\0\1\x68b\0\0\1\x65c")))
        self.push(packet(200, (cc + 1) & 15, pes(b"\0\0\1\x41next")))
        return self.begin()[1].value

    def test_audio_selects_recent_two_second_key_without_changing_normal_join(self):
        self.setup_cache(27)
        positions = [self.timed_h264_key(t, 2 * i) for i, t in enumerate((1000, 2000, 2500, 3000, 3500, 4500))]
        self.lib.cache_test_time(5000)
        self.assertEqual(self.audio_begin()[:2], (1, positions[3]))
        self.assertEqual(self.begin()[1].value, positions[-1])
        self.lib.cache_test_time(7001)
        self.assertEqual(self.audio_begin()[0], 0)  # no fresh stream

    def test_audio_key_ring_wrap_gap_and_fallback(self):
        self.setup_cache(27)
        positions = [self.timed_h264_key(1000 + 100 * i, 2 * i) for i in range(20)]
        self.lib.cache_test_time(3000)
        self.assertEqual(self.audio_begin()[:2], (1, positions[4]))  # oldest retained of sixteen
        self.push(packet(201, 0, b"audio"))
        self.push(packet(201, 2, b"gap"))
        self.assertEqual(self.audio_begin()[0], 0)

    def test_audio_skips_evicted_key_and_stale_older_key(self):
        self.setup_cache(27)
        old = self.timed_h264_key(1000, 0)
        for i in range(45000):
            self.push(packet(201, i & 15, b"a"))
        latest = self.timed_h264_key(3100, 2)
        self.lib.cache_test_time(3200)
        self.assertNotEqual(old, latest)
        self.assertEqual(self.audio_begin()[:2], (1, latest))
        self.lib.cache_test_time(4400)
        self.push(packet(201, 45000 & 15, b"a"))
        self.assertEqual(self.audio_begin()[:2], (1, latest))  # older key exceeds age limit

    def test_h264_requires_idr_and_preserves_programme(self):
        self.setup_cache(27)
        self.push(packet(200, 0, pes(b"\0\0\1\x67abcd\0\0\1\x68abcd")))
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(200, 1, b"\0\0", False))
        self.push(packet(200, 2, b"\1\x65slice", False))
        self.push(packet(200, 3, pes(b"\0\0\1\x41next")))
        result, cursor, prefix = self.begin()
        self.assertEqual(result, 1)
        self.assertEqual(len(prefix), 3 * TS)
        self.assertEqual(prefix[13:17], b"\0\5\xe0\x64")
        self.assertEqual(prefix[2 * TS + 5], 0x90)
        self.push(packet(500, 0, b"unrelated programme"))
        data = C.create_string_buffer(20 * TS)
        self.assertEqual(self.lib.ts_cache_queued(self.cache, cursor), 4)
        size = self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data))
        self.assertEqual(size, 4 * TS)
        self.assertTrue(all(data.raw[i + 2] == 200 for i in range(0, size, TS)))
        gap = packet(200, 7, pes(b"gap"))
        self.push(gap)
        self.assertEqual(self.begin()[0], 0)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data)), TS)
        self.assertEqual(data.raw[:TS], gap)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data)), 0)
        self.assertEqual(self.lib.ts_cache_queued(self.cache, cursor), 0)

    def test_mpeg_requires_i_picture(self):
        self.setup_cache(2)
        self.push(packet(200, 0, pes(b"\0\0\1\xb3seq\0\0\1\0\0\x10")))
        self.push(packet(200, 1, pes(b"next")))
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(200, 2, pes(b"\0\0\1\xb3seq\0\0\1\0\0\x08")))
        self.push(packet(200, 3, pes(b"next")))
        self.assertEqual(self.begin()[0], 1)


    def keyframe(self, cc=0):
        self.push(packet(200, cc, pes(b"\0\0\1\xb3seq\0\0\1\0\0\x08")))
        self.push(packet(200, (cc + 1) & 15, pes(b"next")))

    def test_gap_preserves_active_reader_and_requires_fresh_access_for_new_join(self):
        self.setup_cache(2)
        self.keyframe()
        result, cursor, _ = self.begin()
        self.assertEqual(result, 1)
        # A client is allowed to drain already queued packets, even when
        # an incoming CC jump invalidates the current join position.
        gap = packet(200, 5, pes(b"gap"))
        self.push(gap)
        self.assertEqual(self.begin()[0], 0)
        data = C.create_string_buffer(8 * TS)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data)),
                         3 * TS)
        self.assertEqual(data.raw[2 * TS:3 * TS], gap)

        # TEI and scrambled payload must be omitted, without closing readers.
        invalid = bytearray(packet(200, 6, pes(b"bad")))
        invalid[1] |= 0x80
        self.push(bytes(invalid))
        scrambled = bytearray(packet(200, 7, pes(b"scrambled")))
        scrambled[3] |= 0x80
        self.push(bytes(scrambled))
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data)), 0)

        self.keyframe(8)
        self.assertEqual(self.begin()[0], 0)
        # New joins require fresh PMT and PCR and a complete random-access PES.
        self.push(packet(100, 1, b"\0" + self.pmt))
        self.keyframe(10)
        self.assertEqual(self.begin()[0], 0)
        self.push(bytes([0x47, 0, 200, 0x2b, 183, 0x10]) + bytes(6) + bytes([255]) * 176)
        self.push(packet(200, 12, pes(b"\0\0\1\xb3seq\0\0\1\0\0\x08")))
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(200, 13, pes(b"next")))
        self.assertEqual(self.begin()[0], 1)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, len(data)),
                         8 * TS)

    def test_bad_pmt_crc_and_truncated_section(self):
        self.setup_cache(2, pmt=False)
        bad = self.pmt[:-1] + bytes([self.pmt[-1] ^ 1])
        self.push(packet(100, 0, b"\0" + bad))
        self.keyframe()
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(100, 1, b"\0" + self.pmt[:10]))
        self.keyframe(2)
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(100, 2, self.pmt[10:], False))
        self.keyframe(4)
        result, _, prefix = self.begin()
        self.assertEqual(result, 1)
        self.assertEqual(len(prefix), 4 * TS)
        self.assertEqual(prefix[TS:2 * TS], packet(100, 1, b"\0" + self.pmt[:10]))
        self.assertEqual(prefix[2 * TS:3 * TS], packet(100, 2, self.pmt[10:], False))

    def test_reject_crc_valid_malformed_pmt(self):
        self.setup_cache(2, pmt=False)
        # A section length smaller than the fixed header cannot become a
        # complete PMT even when carried across TS packets with valid CRC.
        short = section(bytes([2, 0xb0, 9, 0, 5, 0xc1, 0, 0]))
        self.push(packet(100, 0, b"\0" + short[:3]))
        self.push(packet(100, 1, short[3:], False))
        self.keyframe()
        self.assertEqual(self.begin()[0], 0)
        # Program descriptor length extends beyond the section boundary.
        malformed = bytearray(self.pmt[:-4])
        malformed[11] = 100
        self.push(packet(100, 2, b"\0" + section(malformed)))
        self.keyframe(2)
        self.assertEqual(self.begin()[0], 0)
        self.push(packet(100, 3, b"\0" + self.pmt))
        self.keyframe(4)
        self.assertEqual(self.begin()[0], 1)

    def test_stale_data_and_access_point(self):
        self.setup_cache(2)
        self.keyframe()
        self.assertEqual(self.begin()[0], 1)
        self.lib.cache_test_time(2001)
        self.assertEqual(self.begin()[0], 0)
        self.lib.cache_test_time(4501)
        self.push(packet(201, 0, b"fresh audio"))
        self.assertEqual(self.begin()[0], 0)

    def test_cursor_overrun(self):
        self.setup_cache(2)
        self.keyframe()
        result, cursor, _ = self.begin()
        self.assertEqual(result, 1)
        for i in range(8 * 1024 * 1024 // TS + 1):
            self.push(packet(201, i & 15, b"audio"))
        self.assertEqual(self.begin()[0], 0)
        data = C.create_string_buffer(TS)
        self.assertEqual(self.lib.ts_cache_queued(self.cache, cursor), C.c_size_t(-1).value)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, TS),
                         C.c_size_t(-1).value)


    def test_successful_read_across_ring_wrap(self):
        self.setup_cache(2)
        history_packets = 8 * 1024 * 1024 // TS
        # A keyframe will land in the final physical ring slot.
        for i in range(history_packets - 4):
            self.lib.ts_cache_push_at(self.cache, packet(201, i & 15, b"audio"), 1000)
        self.keyframe()
        result, cursor, _ = self.begin()
        self.assertEqual(result, 1)
        data = C.create_string_buffer(2 * TS)
        self.assertEqual(self.lib.ts_cache_read(self.cache, C.byref(cursor), data, 2 * TS), 2 * TS)
        self.assertEqual(data.raw[2], 200)
        self.assertEqual(data.raw[TS + 2], 200)
        self.assertEqual(data.raw[TS + 3] & 15, 1)


if __name__ == "__main__":
    unittest.main()
