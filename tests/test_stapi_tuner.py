"""Exercise the tuner handoff without vendor hardware."""
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
from gateway import live, tuner
from gateway.browser_ts import BrowserTS

ROW = dict(frequency_khz=482000, service_id=2, pids=[0, 17, 60], modulation=4, symbol_rate=6875,
           pmt_pid=200, pcr_pid=60, streams=[{"pid": 60, "type": 27}, {"pid": 61, "type": 15}])
PACKET = bytes([0x47, 0x40, 0, 0x10]) + bytes(184)


class TunerTests(unittest.TestCase):
    def test_switch_wakes_blocked_https_writer(self):
        manager = tuner.Tuner()
        # Match the HTTPS transport. Linux AF_UNIX and TCP wake blocked
        # writers differently on shutdown(SHUT_WR).
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            reader = socket.create_connection(listener.getsockname())
            writer, _ = listener.accept()
        with writer, reader:
            writer.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            writer.settimeout(3)
            first = manager.acquire("stream", "A", connection=writer)
            def send():
                try:
                    writer.sendall(bytes(1024 * 1024))
                except OSError:
                    pass
                finally:
                    manager.release(first)
            sender = threading.Thread(target=send)
            sender.start()
            self.assertTrue(reader.recv(1))
            switch = threading.Thread(target=manager.acquire, args=("stream", "A"))
            switch.start()
            sender.join(1)
            self.assertFalse(sender.is_alive())
            switch.join(1)
            self.assertIsNotNone(manager.current)
            self.assertIsNot(manager.current, first)

    def test_only_latest_same_owner_request_can_switch(self):
        manager = tuner.Tuner()
        first = manager.acquire("stream", "A")
        self.assertIsNone(manager.acquire("stream", "B"))
        self.assertIsNone(manager.acquire("scan"))
        self.assertFalse(first.stop.is_set())
        results = {}
        def request(key):
            results[key] = manager.acquire("stream", "A")
        middle = threading.Thread(target=request, args=("middle",))
        middle.start()
        self.assertTrue(first.stop.wait(2))
        latest = threading.Thread(target=request, args=("latest",))
        latest.start()
        middle.join(2)
        self.assertIsNone(results["middle"])
        manager.release(first)
        latest.join(2)
        self.assertIsNotNone(results["latest"])
        self.assertIs(manager.current, results["latest"])
        manager.release(results["latest"])
        scan = manager.acquire("scan")
        self.assertIsNone(manager.acquire("scan"))
        self.assertIsNone(manager.acquire("stream", "A"))
        manager.release(scan)

    def test_browser_stream_normalizes_split_reads_and_passes_tuning(self):
        manager = tuner.Tuner()
        lease = manager.acquire("stream", "A")
        pmt = bytes([0x47, 0x40, 200, 0x10]) + bytes(184)
        media = bytes([0x47, 0, 60, 0x10]) + bytes(184)
        channel = Mock()
        channel.recv.side_effect = [PACKET + pmt[:50], pmt[50:] + media, b""]
        with patch.object(manager.bridge, "open", return_value=channel) as launch, \
                patch.object(tuner.select, "select", return_value=([channel], [], [])):
            result = b"".join(tuner.packets(lease, ROW, BrowserTS(ROW)))
        self.assertEqual(result, BrowserTS(ROW).feed(PACKET + pmt + media))
        launch.assert_called_once_with(ROW, [0, 200, 60, 61])
        channel.close.assert_called_once()

    def test_cancel_stalled_tune_closes_channel_and_scan_reaps_worker(self):
        manager = tuner.Tuner()
        lease = manager.acquire("stream", "A")
        channel = Mock()
        def select(*args):
            lease.stop.set()
            return [], [], []
        with patch.object(manager.bridge, "open", return_value=channel), \
                patch.object(manager.bridge, "close") as close, \
                patch.object(tuner.select, "select", side_effect=select):
            self.assertEqual(list(tuner.packets(lease, ROW)), [])
            channel.close.assert_called_once()
            manager.release(lease)
            close.assert_not_called()
            self.assertIsNotNone(manager.acquire("scan"))
            close.assert_called_once()

    def test_idle_worker_exits_but_stale_timer_cannot_stop_new_stream(self):
        manager = tuner.Tuner()
        with patch.object(tuner, "IDLE_SECONDS", 0.05), \
                patch.object(manager.bridge, "close") as close:
            manager.release(manager.acquire("stream", "A"))
            timer = manager.idle_timer
            second = manager.acquire("udp", "A")
            timer.join(1)
            close.assert_not_called()
            manager.release(second)
            manager.idle_timer.join(1)
            close.assert_called_once()

    def test_worker_in_sdk_shutdown_is_reaped_before_next_channel(self):
        bridge = live.LiveBridge()
        self.addCleanup(bridge.close)
        old = bridge.process = Mock()
        old.poll.return_value = None
        bridge.control, other = socket.socketpair()
        other.close()  # Fatal capture failure, but SDK cleanup is still running.
        with patch.object(live.subprocess, "Popen") as start:
            def launch(*args, stdin, **kwargs):
                old.wait.assert_called_once()
                self.worker = stdin.dup()
                self.addCleanup(self.worker.close)
                return Mock()
            start.side_effect = launch
            with bridge.open(ROW, ROW["pids"]):
                start.assert_called_once()
                tag, fds, _, _ = socket.recv_fds(self.worker, 1, 1)
                with socket.socket(fileno=fds[0]) as channel:
                    self.assertEqual(tag, b"T")
                    self.assertEqual(len(channel.recv(112, socket.MSG_WAITALL)), 112)

    def test_udp_datagrams_are_aligned_and_session_scoped(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(1)
            with patch.object(tuner, "packets", side_effect=lambda *_: (p for p in [PACKET * 9])):
                tuner.send_udp(tuner.Lease("udp", "A"), ROW, receiver.getsockname(), lambda: True)
                self.assertEqual(receiver.recv(2048), PACKET * 7)
                self.assertEqual(receiver.recv(2048), PACKET * 2)
                tuner.send_udp(tuner.Lease("udp", "A"), ROW, receiver.getsockname(), lambda: False)
                self.assertFalse(tuner.select.select([receiver], [], [], 0)[0])
