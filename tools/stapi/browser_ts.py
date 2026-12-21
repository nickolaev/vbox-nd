"""Normalize DVB PSI for one selected service without changing media."""


def crc32(data):
    crc = 0xffffffff
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    return crc


def with_crc(data):
    return bytes(data) + crc32(data).to_bytes(4, 'big')


def pid_field(pid):
    return bytes((0xe0 | (pid >> 8), pid & 255))


class BrowserTS:
    def __init__(self, row):
        def number(value, lower, upper):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError('invalid service or PID')
            return value
        sid = number(row['service_id'], 1, 65535)
        self.pmt_pid = number(row['pmt_pid'], 1, 8190)
        pcr = number(row['pcr_pid'], 1, 8190)
        streams = row['streams']
        def select(types):
            return next((s for kind in types for s in streams if s.get('type') == kind), {})
        video_stream = select((27, 2))
        audio_stream = select((15, 3, 4))
        self.video_type, self.audio_type = video_stream.get('type'), audio_stream.get('type')
        video, audio = video_stream.get('pid'), audio_stream.get('pid')
        video = number(video, 1, 8190)
        audio = number(audio, 1, 8190)
        self.video_pid = video
        self.video_cc_offset = 0
        if len({self.pmt_pid, video, audio}) != 3 or pcr == self.pmt_pid:
            raise ValueError('conflicting PIDs')
        self.pids = list(dict.fromkeys((0, self.pmt_pid, pcr, video, audio)))
        sid_bytes = sid.to_bytes(2, 'big')
        self.pat = with_crc(b'\x00\xb0\x0d\x00\x01\xc1\x00\x00' + sid_bytes + pid_field(self.pmt_pid))
        entries = bytes((self.video_type,)) + pid_field(video) + b'\xf0\x00' + bytes((self.audio_type,)) + pid_field(audio) + b'\xf0\x00'
        self.pmt = with_crc(b'\x02\xb0\x17' + sid_bytes + b'\xc1\x00\x00' + pid_field(pcr) + b'\xf0\x00' + entries)
        self.counters = {0: 0, self.pmt_pid: 0}
        self.pending = b''

    def transform(self, packet):
        if len(packet) != 188 or packet[0] != 0x47:
            raise ValueError('invalid transport packet')
        pid = ((packet[1] & 31) << 8) | packet[2]
        if self.video_type == 2 and pid == self.video_pid:
            return self._mpeg2_video(packet)
        if pid not in self.counters:
            return packet
        counter = self.counters[pid]
        self.counters[pid] = (counter + 1) & 15
        section = self.pat if pid == 0 else self.pmt
        header = bytes((0x47, 0x40 | (pid >> 8), pid & 255, 0x10 | counter))
        return (header + b'\x00' + section).ljust(188, b'\xff')

    def _mpeg2_video(self, packet):
        packet = bytearray(packet)
        control = (packet[3] >> 4) & 3
        if control == 0:
            raise ValueError('invalid transport adaptation control')
        has_payload = control in (1, 3)
        source_cc = packet[3] & 15
        packet[3] = (packet[3] & 0xf0) | ((source_cc + self.video_cc_offset) & 15)
        start = 4 if control == 1 else 5 + packet[4]
        if start > 188:
            raise ValueError('invalid adaptation length')
        payload = packet[start:] if has_payload else b''
        # Only mark a complete I-picture header found in the first PES packet.
        # Headers split across TS packets are intentionally left unmarked.
        is_key = False
        if (packet[1] & 0x40 and len(payload) >= 9 and payload[:3] == b'\x00\x00\x01'
                and 0xe0 <= payload[3] <= 0xef and payload[6] & 0xc0 == 0x80):
            pes_end = 9 + payload[8]
            if pes_end <= len(payload):
                pos = payload.find(b'\x00\x00\x01\x00', pes_end)
                is_key = pos >= 0 and pos + 5 < len(payload) and ((payload[pos + 5] >> 3) & 7) == 1
        if not is_key:
            return bytes(packet)
        if control == 3 and packet[4] >= 1:
            packet[5] |= 0x40
            return bytes(packet)
        # Make room for adaptation flags without discarding media. A second
        # padded packet carries the displaced trailing bytes.
        displaced = bytes(payload[-(2 if control == 1 else 1):])
        packet[3] = (packet[3] & 0xcf) | 0x30
        packet[4:] = b'\x01\x40' + bytes(payload[:-len(displaced)])
        self.video_cc_offset = (self.video_cc_offset + 1) & 15
        extra_cc = (source_cc + self.video_cc_offset) & 15
        padding = 183 - len(displaced)
        extra = bytes((0x47, (self.video_pid >> 8) & 31, self.video_pid & 255,
                       0x30 | extra_cc, padding, 0))
        return bytes(packet) + extra + b'\xff' * (padding - 1) + displaced

    def feed(self, chunk):
        data = self.pending + chunk
        n = len(data) // 188 * 188
        self.pending = data[n:]
        return b''.join(self.transform(data[i:i + 188]) for i in range(0, n, 188))
