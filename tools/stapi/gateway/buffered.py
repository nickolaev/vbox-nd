"""Opt-in warm capture for at most two explicitly selected DVB-C multiplexes."""
import struct

from .live import LiveBridge

MAX_PROGRAMMES = 4
PROGRAMME_WORDS = 30


def programme_words(row):
    pids = row["pids"]
    video = next((stream for stream in row["streams"]
                  if isinstance(stream, dict) and stream.get("type") in (2, 27)), None)
    if not video or not 1 <= len(pids) <= 24 or len(set(pids)) != len(pids):
        raise ValueError("unsupported buffered programme")
    values = (row["service_id"], row["pmt_pid"], row["pcr_pid"], video["pid"],
              video["type"], len(pids), *pids)
    if not all(type(value) is int and 0 <= value <= 65535 for value in values):
        raise ValueError("invalid buffered programme")
    if not {0, row["pmt_pid"], row["pcr_pid"], video["pid"]}.issubset(pids):
        raise ValueError("missing buffered programme PID")
    return (*values, *([0] * (24 - len(pids))))


def multiplex(row):
    return row["frequency_khz"], row.get("modulation", 6), row.get("symbol_rate", 6900)


class BufferedBridge(LiveBridge):
    def __init__(self, groups):
        super().__init__()
        if (not 1 <= len(groups) <= 2 or
                any(not 1 <= len(rows) <= MAX_PROGRAMMES for rows in groups)):
            raise ValueError("select one to four programmes per tuner")
        self.config = []
        self.programmes = {}
        frequencies = set()
        for index, rows in enumerate(groups):
            mux = multiplex(rows[0])
            if mux in frequencies or any(multiplex(row) != mux for row in rows):
                raise ValueError("each tuner must have a distinct multiplex")
            frequencies.add(mux)
            if len({pid for row in rows for pid in row["pids"]}) > 24:
                raise ValueError("too many hardware filter PIDs")
            words = [index, *mux, len(rows)]
            for row in rows:
                key = (*mux, row["service_id"])
                if key in self.programmes:
                    raise ValueError("duplicate buffered programme")
                self.programmes[key] = (index, row["service_id"], tuple(row["pids"]))
                words.extend(programme_words(row))
            words.extend([0] * (PROGRAMME_WORDS * (MAX_PROGRAMMES - len(rows))))
            self.config.append(struct.pack(f"={len(words)}I", *words))

    def prepare(self):
        if self._start("buffered"):
            try:
                for header in self.config:
                    with self._channel(b"C", header) as client:
                        client.settimeout(10)
                        if client.recv(1) != b"1":
                            raise OSError("bridge rejected buffered capture")
            except BaseException:
                self.close()
                raise

    def ready(self, row):
        index, service, _ = self.programmes[(*multiplex(row), row["service_id"])]
        if self.mode != "buffered":
            return False
        with self._channel(b"R", struct.pack("=2I", index, service)) as client:
            client.settimeout(2)
            return client.recv(1) == b"1"

    def open(self, row, pids, fast=False):
        item = self.programmes.get((*multiplex(row), row["service_id"]))
        if item is None or tuple(pids) != item[2]:
            return super().open(row, pids)
        try:
            self.prepare()
        except OSError:
            # Unsupported or unavailable second frontend. The normal single
            # tuner mode remains available after full SDK cleanup.
            return super().open(row, pids)
        if fast:
            streams = row.get("streams", [])
            video = next((stream for stream in streams if stream.get("type") in (2, 27)), None)
            audio = next((stream for stream in streams if stream.get("type") == 3), None)
            audio = audio or next((stream for stream in streams if stream.get("type") == 4), None)
            if (video and video.get("type") == 27 and audio
                    and not any(stream.get("type") == 15 for stream in streams)
                    and type(audio.get("pid")) is int and 0 < audio["pid"] < 8192
                    and audio["pid"] in pids
                    and audio["pid"] not in (17, row["pmt_pid"], row["pcr_pid"], video["pid"])):
                return self._channel(b"F", struct.pack("=3I", *item[:2], audio["pid"]))
        return self._channel(b"S", struct.pack("=2I", *item[:2]))

    def open_uncached(self, row, pids):
        return super().open(row, pids)
