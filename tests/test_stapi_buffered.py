"""Verify the opt-in buffered bridge using synthetic catalogue entries."""
import contextlib
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
from gateway import buffered, device, live, tuner


def programme(frequency, service, pmt, video, codec=27):
    return dict(frequency_khz=frequency, modulation=4, symbol_rate=6875,
                service_id=service, pmt_pid=pmt, pcr_pid=video,
                pids=[0, pmt, video, video + 1],
                streams=[{"pid": video, "type": codec},
                         {"pid": video + 1, "type": 15}])


SD = programme(306000, 2001, 200, 201, 2)
AVC = programme(306000, 2003, 300, 301)
HD = programme(482000, 2906, 400, 401)


class BufferedBridgeTests(unittest.TestCase):
    def test_selects_programme_on_second_tuner_and_reuses_configuration(self):
        bridge = buffered.BufferedBridge([[SD, AVC], [HD]])
        config0 = (0, 306000, 4, 6875, 2,
                   2001, 200, 201, 201, 2, 4, 0, 200, 201, 202, *([0] * 20),
                   2003, 300, 301, 301, 27, 4, 0, 300, 301, 302, *([0] * 80))
        config1 = (1, 482000, 4, 6875, 1,
                   2906, 400, 401, 401, 27, 4, 0, 400, 401, 402, *([0] * 110))
        reply, stream = MagicMock(), MagicMock()
        reply.__enter__.return_value.recv.return_value = b"1"
        with patch.object(bridge, "_start", side_effect=[True, False]) as start, \
                patch.object(bridge, "_channel", side_effect=[reply, reply, stream, stream]) as channel:
            self.assertIs(bridge.open(HD, HD["pids"]), stream)
            self.assertIs(bridge.open(AVC, AVC["pids"]), stream)
        self.assertEqual(start.call_args_list, [call("buffered"), call("buffered")])
        self.assertEqual(channel.call_args_list, [
            call(b"C", struct.pack("=125I", *config0)),
            call(b"C", struct.pack("=125I", *config1)),
            call(b"S", struct.pack("=2I", 1, 2906)),
            call(b"S", struct.pack("=2I", 0, 2003)),
        ])

    def test_fast_open_uses_catalogue_mpeg_audio_pid_and_other_modes_keep_s_tag(self):
        hd = dict(HD, pids=[*HD["pids"], 403], streams=[
            {"pid": 401, "type": 27}, {"pid": 402, "type": 4}, {"pid": 403, "type": 3}])
        bridge = buffered.BufferedBridge([[hd]])
        with patch.object(bridge, "prepare"), patch.object(bridge, "_channel") as channel:
            bridge.open(hd, hd["pids"], fast=True)
            bridge.open(hd, hd["pids"])
            channel.assert_has_calls([call(b"F", struct.pack("=3I", 0, 2906, 403)),
                                      call(b"S", struct.pack("=2I", 0, 2906))])
        no_mpeg = dict(hd, streams=[{"pid": 401, "type": 27}, {"pid": 402, "type": 15}])
        with patch.object(bridge, "prepare"), patch.object(bridge, "_channel") as channel:
            bridge.open(no_mpeg, no_mpeg["pids"], fast=True)
            channel.assert_called_once_with(b"S", struct.pack("=2I", 0, 2906))

    def test_fast_rejects_reserved_or_conflicting_audio_pids(self):
        bridge = buffered.BufferedBridge([[HD]])
        for pid in (0, 17, HD["pmt_pid"], HD["pcr_pid"], 8192):
            row = dict(HD, streams=[{"pid": 401, "type": 27}, {"pid": pid, "type": 3}])
            with self.subTest(pid=pid), patch.object(bridge, "prepare"), \
                    patch.object(bridge, "_channel") as channel:
                bridge.open(row, row["pids"], fast=True)
                channel.assert_called_once_with(b"S", struct.pack("=2I", 0, 2906))

    def test_fast_unselected_programme_remains_uncached(self):
        bridge = buffered.BufferedBridge([[SD]])
        with patch.object(bridge, "prepare") as prepare, patch.object(live.LiveBridge, "open") as normal:
            bridge.open(HD, HD["pids"], fast=True)
            normal.assert_called_once_with(HD, HD["pids"])
            prepare.assert_not_called()

    def test_readiness_only_queries_buffered_worker(self):
        bridge = buffered.BufferedBridge([[SD], [HD]])
        reply = MagicMock()
        reply.__enter__.return_value.recv.side_effect = [b"0", b"1"]
        with patch.object(bridge, "_channel", return_value=reply) as channel:
            self.assertFalse(bridge.ready(HD))
            channel.assert_not_called()
            bridge.mode = "buffered"
            self.assertFalse(bridge.ready(HD))
            self.assertTrue(bridge.ready(HD))
            self.assertEqual(channel.call_args_list, [
                call(b"R", struct.pack("=2I", 1, 2906)),
                call(b"R", struct.pack("=2I", 1, 2906)),
            ])

    def test_unselected_programme_or_different_pids_use_normal_stream(self):
        bridge = buffered.BufferedBridge([[SD]])
        for row, pids in [(HD, HD["pids"]), (SD, [0, SD["pmt_pid"], SD["pcr_pid"]])]:
            with self.subTest(row=row["service_id"], pids=pids), \
                    patch.object(bridge, "prepare") as prepare, \
                    patch.object(live.LiveBridge, "open") as normal:
                self.assertIs(bridge.open(row, pids), normal.return_value)
                normal.assert_called_once_with(row, pids)
                prepare.assert_not_called()

    def test_rejected_configuration_closes_worker_before_normal_stream(self):
        bridge = buffered.BufferedBridge([[SD], [HD]])
        accepted, rejected = MagicMock(), MagicMock()
        accepted.__enter__.return_value.recv.return_value = b"1"
        rejected.__enter__.return_value.recv.return_value = b"0"
        with patch.object(bridge, "_start", return_value=True), \
                patch.object(bridge, "_channel", side_effect=[accepted, rejected]), \
                patch.object(bridge, "close") as close, \
                patch.object(live.LiveBridge, "open") as normal:
            def normal_stream(*args):
                close.assert_called_once()
                return "normal"
            normal.side_effect = normal_stream
            self.assertEqual(bridge.open(SD, SD["pids"]), "normal")
            normal.assert_called_once_with(SD, SD["pids"])

    def test_invalid_groups_are_rejected(self):
        missing_pmt = dict(SD, pids=[0, 201, 202])
        unsupported = dict(SD, streams=[{"pid": 201, "type": 6}])
        crowded = dict(SD, pids=[0, 200, *range(201, 223)])
        cases = [[], [[]], [[SD, AVC, HD]], [[SD], [AVC]], [[SD, HD]],
                 [[SD, SD]], [[missing_pmt]], [[unsupported]], [[crowded, AVC]]]
        for groups in cases:
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                buffered.BufferedBridge(groups)

    def test_empty_buffer_retries_without_splicing_started_streams(self):
        packet = b"\x47" + bytes(187)
        for started in (False, True):
            with self.subTest(started=started):
                bridge = buffered.BufferedBridge([[SD]])
                bridge.mode = "buffered"
                lease = tuner.Lease("stream", "viewer", bridge=bridge)
                cached, peer = socket.socketpair()
                raw, source = socket.socketpair()
                with cached, peer, raw, source:
                    if started:
                        peer.sendall(packet)
                    peer.close()
                    source.sendall(packet)
                    source.close()
                    with patch.object(bridge, "open", return_value=cached), \
                            patch.object(bridge, "open_uncached", return_value=raw) as fallback:
                        self.assertEqual(list(tuner.packets(lease, SD)), [packet])
                        if started:
                            fallback.assert_not_called()
                        else:
                            fallback.assert_called_once_with(SD, SD["pids"])

    def test_fast_stream_flag_reaches_buffered_bridge(self):
        packet = b"\x47" + bytes(187)
        bridge = buffered.BufferedBridge([[HD]])
        lease = tuner.Lease("stream", "viewer", bridge=bridge)
        client, peer = socket.socketpair()
        with client, peer:
            peer.sendall(packet)
            peer.close()
            with patch.object(bridge, "open", return_value=client) as opened:
                self.assertEqual(list(tuner.packets(lease, HD, fast=True)), [packet])
                opened.assert_called_once_with(HD, HD["pids"], fast=True)

    def test_udp_and_browser_use_live_path(self):
        packet = b"\x47" + bytes(187)
        bridge = buffered.BufferedBridge([[SD]])
        for kind, normalizer in (("udp", None), ("stream", MagicMock(pids=SD["pids"]))):
            with self.subTest(kind=kind, browser=normalizer is not None):
                client, peer = socket.socketpair()
                with client, peer:
                    peer.sendall(packet)
                    peer.close()
                    if normalizer is not None:
                        normalizer.feed.side_effect = lambda data: data
                    lease = tuner.Lease(kind, "viewer", bridge=bridge)
                    with patch.object(bridge, "open_uncached", return_value=client) as normal, \
                            patch.object(bridge, "open") as cached:
                        self.assertEqual(list(tuner.packets(lease, SD, normalizer)), [packet])
                        normal.assert_called_once_with(SD, SD["pids"])
                        cached.assert_not_called()


class BufferedDeviceTests(unittest.TestCase):
    def test_selects_four_programmes_on_each_tuner(self):
        groups = [[programme(frequency, 2000 + group * 100 + i,
                             100 + i * 10, 200 + i * 10)
                   for i in range(4)]
                  for group, frequency in enumerate((306000, 482000))]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            (path / "services.jsonl").write_text("".join(
                json.dumps(row) + "\n" for group in groups for row in group))
            (path / "buffered-channels.json").write_text(json.dumps([
                [f"{row['frequency_khz']}/{row['service_id']}" for row in group]
                for group in groups]))
            bridge = device.Device(path).tuner.bridge
            self.assertIsInstance(bridge, buffered.BufferedBridge)
            self.assertEqual(len(bridge.programmes), 8)
            for index, header in enumerate(bridge.config):
                words = struct.unpack("=125I", header)
                self.assertEqual(words[0], index)
                self.assertEqual(words[4], 4)
                self.assertEqual([words[5 + i * 30] for i in range(4)],
                                 [row["service_id"] for row in groups[index]])

    def test_opt_in_configuration_uses_catalogue_and_ignores_stale_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            catalogue = path / "services.jsonl"
            catalogue.write_text("".join(json.dumps(row) + "\n" for row in [SD, AVC, HD]))
            configured = path / "buffered-channels.json"
            self.assertIs(type(device.Device(path).tuner.bridge), live.LiveBridge)
            configured.write_text(json.dumps([["306000/2001", "306000/2003"], ["482000/2906"]]))
            self.assertIsInstance(device.Device(path).tuner.bridge, buffered.BufferedBridge)
            catalogue.write_text(json.dumps(SD) + "\n")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIs(type(device.Device(path).tuner.bridge), live.LiveBridge)

    def test_malformed_configuration_keeps_normal_bridge(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            config = path / "buffered-channels.json"
            for value in ["{", "null", "[]", '["306000/2001"]', "[[42]]"]:
                with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()):
                    config.write_text(value)
                    self.assertIs(type(device.Device(path).tuner.bridge), live.LiveBridge)


if __name__ == "__main__":
    unittest.main()
