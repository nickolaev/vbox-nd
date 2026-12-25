"""Priority boundaries, generator lifetime and capture process inheritance."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/stapi"))
from gateway import live, priority, tuner

ROW = dict(frequency_khz=482000, service_id=2, pids=[0, 17, 60])
PACKET = bytes([0x47, 0x40, 0, 0x10]) + bytes(184)


class PriorityTests(unittest.TestCase):
    @contextmanager
    def scheduler(self, initial=0):
        state = {"nice": initial}

        def set_value(which, who, value):
            self.assertEqual((which, who), (priority.os.PRIO_PROCESS, 0))
            state["nice"] = value

        with ExitStack() as stack:
            stack.enter_context(patch.object(priority.sys, "platform", "linux"))
            stack.enter_context(patch.object(priority.os, "getpriority",
                                             side_effect=lambda *_: state["nice"]))
            setter = stack.enter_context(patch.object(priority.os, "setpriority",
                                                      side_effect=set_value))
            yield state, setter

    def test_scope_restores_original_priority_and_preserves_stronger_priority(self):
        for original in (0, 8, priority.STREAM_NICE, priority.STREAM_NICE - 5):
            with self.subTest(original=original), self.scheduler(original) as (state, setter):
                with priority.streaming_priority():
                    self.assertEqual(state["nice"], min(original, priority.STREAM_NICE))
                    with priority.streaming_priority():
                        self.assertEqual(state["nice"], min(original, priority.STREAM_NICE))
                self.assertEqual(state["nice"], original)
                self.assertEqual(setter.call_count, 0 if original <= priority.STREAM_NICE else 2)

    def test_non_linux_does_not_change_process_priority(self):
        with patch.object(priority.sys, "platform", "darwin"), \
                patch.object(priority.os, "getpriority") as get, \
                patch.object(priority.os, "setpriority") as set:
            with priority.streaming_priority():
                pass
        get.assert_not_called()
        set.assert_not_called()

    def test_permission_failure_logs_and_keeps_streaming_available(self):
        with self.scheduler() as (state, setter), \
                self.assertLogs("gateway.priority", level="WARNING") as logs:
            setter.side_effect = PermissionError("not permitted")
            with priority.streaming_priority():
                self.assertEqual(state["nice"], 0)
        self.assertIn("Cannot prioritize streaming", logs.output[0])
        setter.assert_called_once()

    def test_generator_keeps_output_prioritized_and_restores_on_close(self):
        lease = SimpleNamespace(bridge=Mock(), stop=threading.Event())
        channel = lease.bridge.open.return_value
        channel.recv.return_value = PACKET
        with self.scheduler(8) as (state, _), \
                patch.object(tuner.select, "select", return_value=([channel], [], [])):
            stream = tuner.packets(lease, ROW)
            self.assertEqual(state["nice"], 8)  # Lazy generator has not entered.
            self.assertEqual(next(stream), PACKET)
            self.assertEqual(state["nice"], priority.STREAM_NICE)  # HTTP/UDP write.
            stream.close()
            self.assertEqual(state["nice"], 8)
        channel.close.assert_called_once()

    def test_generator_restores_on_normal_end_cancellation_and_read_failure(self):
        for ending in ("eof", "cancel", "error"):
            with self.subTest(ending=ending), self.scheduler() as (state, _):
                lease = SimpleNamespace(bridge=Mock(), stop=threading.Event())
                channel = lease.bridge.open.return_value
                channel.recv.side_effect = [PACKET, OSError("read failed") if ending == "error" else b""]
                with patch.object(tuner.select, "select", return_value=([channel], [], [])):
                    stream = tuner.packets(lease, ROW)
                    self.assertEqual(next(stream), PACKET)
                    if ending == "cancel":
                        lease.stop.set()
                    with self.assertRaises(OSError if ending == "error" else StopIteration):
                        next(stream)
                self.assertEqual(state["nice"], 0)
                channel.close.assert_called_once()

    def test_generator_restores_when_capture_start_fails(self):
        lease = SimpleNamespace(bridge=Mock(), stop=threading.Event())
        lease.bridge.open.side_effect = OSError("capture unavailable")
        with self.scheduler(3) as (state, _):
            with self.assertRaises(OSError):
                next(tuner.packets(lease, ROW))
            self.assertEqual(state["nice"], 3)

    def test_prewarmed_bridge_is_spawned_at_streaming_priority(self):
        bridge = live.LiveBridge()
        with self.scheduler(4) as (state, _):
            def spawn(*args, **kwargs):
                self.assertEqual(state["nice"], priority.STREAM_NICE)
                self.assertNotIn("preexec_fn", kwargs)
                return Mock()
            with patch.object(live.subprocess, "Popen", side_effect=spawn):
                try:
                    self.assertTrue(bridge._start("buffered"))
                    self.assertEqual(state["nice"], 4)
                finally:
                    bridge.close()

    def test_bridge_spawn_failure_restores_priority(self):
        bridge = live.LiveBridge()
        with self.scheduler(4) as (state, _), \
                patch.object(live.subprocess, "Popen", side_effect=OSError("spawn failed")):
            with self.assertRaises(OSError):
                bridge._start("buffered")
            self.assertEqual(state["nice"], 4)
        self.assertIsNone(bridge.process)

    def test_restore_failure_after_spawn_reaps_child_and_allows_restart(self):
        bridge = live.LiveBridge()
        children = []
        popen = live.subprocess.Popen

        def spawn(*args, **kwargs):
            child = popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                          **kwargs)
            children.append(child)
            return child

        with self.scheduler(4) as (state, setter):
            normal_set = setter.side_effect

            def fail_restore(which, who, value):
                if value == 4:
                    raise OSError("priority restoration failed")
                normal_set(which, who, value)

            setter.side_effect = fail_restore
            with patch.object(live.subprocess, "Popen", side_effect=spawn):
                with self.assertRaisesRegex(OSError, "priority restoration failed"):
                    bridge._start("buffered")
                self.assertEqual(children[0].poll(), 0)
                self.assertIsNone(bridge.process)
                self.assertIsNone(bridge.control)
                self.assertIsNone(bridge.mode)
                self.assertEqual(state["nice"], priority.STREAM_NICE)

                # A subsequent caller can start and close this same bridge.
                state["nice"] = 4
                setter.side_effect = normal_set
                try:
                    self.assertTrue(bridge._start("buffered"))
                    self.assertEqual(state["nice"], 4)
                finally:
                    bridge.close()
                self.assertEqual(children[1].poll(), 0)
                self.assertIsNone(bridge.control)


if __name__ == "__main__":
    unittest.main()
