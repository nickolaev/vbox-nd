import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('browser_ts', Path(__file__).resolve().parents[1] / 'tools/stapi/gateway/browser_ts.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class BrowserTSTest(unittest.TestCase):
    def test_mpeg2_keyframe_marking_preserves_payload_and_continuity(self):
        row = {'service_id': 1, 'pmt_pid': 100, 'pcr_pid': 101,
               'streams': [{'type': 2, 'pid': 101}, {'type': 3, 'pid': 102}]}
        n = m.BrowserTS(row)
        pes = b'\x00\x00\x01\xe0\x00\x00\x80\x00\x00' + b'\x00\x00\x01\x00\x00\x08'
        key = bytes([0x47, 0x40, 101, 0x1f]) + pes.ljust(184, b'\xaa')
        nonkey_pes = pes[:-1] + b'\x10'
        nonkey = bytes([0x47, 0x40, 101, 0x10]) + nonkey_pes.ljust(184, b'\xbb')
        first = n.feed(key[:100]); self.assertEqual(first, b'')
        result = n.feed(key[100:] + nonkey)
        self.assertEqual(len(result), 3 * 188)
        a, b, c = (result[i:i + 188] for i in (0, 188, 376))
        self.assertEqual([a[3] & 15, b[3] & 15, c[3] & 15], [15, 0, 1])
        self.assertEqual(a[4:6], b'\x01\x40')
        self.assertEqual(a[6:] + b[186:], key[4:])
        self.assertEqual(c[4:], nonkey[4:])
        # Preserve source continuity gaps and adaptation-only repetition.
        gap = bytes([0x47, 0x00, 101, 0x15]) + bytes(184)
        adaptation = bytes([0x47, 0x00, 101, 0x25, 183, 0]) + bytes(182)
        result = n.feed(gap + adaptation)
        self.assertEqual(result[3] & 15, 6)
        self.assertEqual(result[191] & 15, 6)

    def test_mpeg2_existing_adaptation_preserves_pcr(self):
        row = {'service_id': 1, 'pmt_pid': 100, 'pcr_pid': 101,
               'streams': [{'type': 2, 'pid': 101}, {'type': 3, 'pid': 102}]}
        n = m.BrowserTS(row)
        pes = b'\x00\x00\x01\xe0\x00\x00\x80\x00\x00\x00\x00\x01\x00\x00\x08'
        pkt = bytes([0x47, 0x40, 101, 0x33, 7, 0x10]) + b'\x01\x02\x03\x04\x05\x06' + pes.ljust(176, b'\xaa')
        result = n.feed(pkt)
        self.assertEqual(result[5], 0x50)
        self.assertEqual(result[6:], pkt[6:])
        self.assertEqual(len(result), 188)

    def test_mpeg2_does_not_mark_pes_header_or_incomplete_picture(self):
        row = {'service_id': 1, 'pmt_pid': 100, 'pcr_pid': 101,
               'streams': [{'type': 2, 'pid': 101}, {'type': 3, 'pid': 102}]}
        n = m.BrowserTS(row)
        fake_picture = b'\x00\x00\x01\x00\x00\x08'
        pes = b'\x00\x00\x01\xe0\x00\x00\x80\x00\x06' + fake_picture
        packet = bytes([0x47, 0x40, 101, 0x10]) + pes.ljust(184, b'\xaa')
        self.assertEqual(n.feed(packet), packet)
        incomplete = b'\x00\x00\x01\xe0\x00\x00\x80\x00\x00' + b'\xaa' * 170 + fake_picture[:5]
        packet = bytes([0x47, 0x40, 101, 0x11]) + incomplete
        self.assertEqual(n.feed(packet), packet)

    def test_tables_and_packet_buffering(self):
        normalizer = m.BrowserTS({'service_id': 2022, 'pmt_pid': 2022, 'pcr_pid': 3325, 'streams': [{'type': 3, 'pid': 12}, {'type': 27, 'pid': 3325}, {'type': 15, 'pid': 4325}]})
        self.assertEqual(normalizer.pids, [0, 2022, 3325, 4325])
        self.assertEqual(m.crc32(normalizer.pat), 0)
        self.assertEqual(m.crc32(normalizer.pmt), 0)
        self.assertEqual(normalizer.pat[8:10], (2022).to_bytes(2, 'big'))
        self.assertEqual(normalizer.pmt[12], 27)
        self.assertEqual(normalizer.pmt[17], 15)
        pat = bytes([0x47, 0x40, 0, 0x10]) + bytes(184)
        pmt = bytes([0x47, 0x40 | (2022 >> 8), 2022 & 255, 0x10]) + bytes(184)
        video = bytes([0x47, 0x00 | (3325 >> 8), 3325 & 255, 0x10]) + bytes(184)
        self.assertEqual(normalizer.feed(pat[:17]), b'')
        result = normalizer.feed(pat[17:] + pmt + video + pat)
        self.assertEqual(len(result), 4 * 188)
        self.assertEqual(result[5:5+len(normalizer.pat)], normalizer.pat)
        self.assertEqual(result[188+5:188+5+len(normalizer.pmt)], normalizer.pmt)
        self.assertEqual(result[376:564], video)
        self.assertEqual(result[3] & 15, 0)
        self.assertEqual(result[564+3] & 15, 1)

    def test_reject_unsupported(self):
        with self.assertRaises(ValueError):
            m.BrowserTS({'service_id': 1, 'pmt_pid': 100, 'pcr_pid': 101, 'streams': []})

    def test_video_audio_combinations_and_preference(self):
        for video_type in (2, 27):
            for audio_type in (3, 4, 15):
                with self.subTest(video=video_type, audio=audio_type):
                    row = {'service_id': 1, 'pmt_pid': 100, 'pcr_pid': 101,
                           'streams': [{'type': video_type, 'pid': 101},
                                       {'type': audio_type, 'pid': 102}]}
                    normalizer = m.BrowserTS(row)
                    self.assertEqual((normalizer.video_type, normalizer.audio_type), (video_type, audio_type))
                    self.assertEqual((normalizer.pmt[12], normalizer.pmt[17]), (video_type, audio_type))
                    self.assertEqual(normalizer.pids, [0, 100, 101, 102])
                    self.assertEqual(m.crc32(normalizer.pmt), 0)
        row['streams'] += [{'type': 2, 'pid': 103}, {'type': 3, 'pid': 104}]
        normalizer = m.BrowserTS(row)
        self.assertEqual((normalizer.video_type, normalizer.audio_type), (27, 15))


if __name__ == '__main__':
    unittest.main()
