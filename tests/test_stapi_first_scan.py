import os
import json
import signal
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FirstScan(unittest.TestCase):
    def test_publisher_filters_incomplete_and_rejects_bad_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            source, result = path / "pending", path / "next"
            row = {"frequency_khz": 482000, "service_id": 2902, "pids": [0, 49, 60]}
            incomplete = {"frequency_khz": 482000, "service_id": 2901}
            source.write_text(json.dumps(row) + "\n" + json.dumps(incomplete) + "\n")
            publish = ROOT / "tools/stapi/publish-scan.py"
            subprocess.run(["python3", publish, source, result], check=True)
            self.assertEqual(json.loads(result.read_text()), row)
            self.assertEqual(result.stat().st_mode & 0o777, 0o644)
            source.write_text(json.dumps({**row, "pids": [8191]}) + "\n")
            failed = subprocess.run(["python3", publish, source, result],
                                    stderr=subprocess.DEVNULL, check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(json.loads(result.read_text()), row)

    def test_missing_frontend_is_retryable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/first-scan.sh").read_text()
            script = script.replace("/home/admin/stapi-lab", str(path))
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            script = script.replace("/dev/stapi/stfrontend_ioctl", str(path / "missing"))
            (path / "script").write_text(script)
            result = subprocess.run(["sh", path / "script"], check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((path / "first-scan.status").read_text(), "failed\n")
            self.assertFalse((path / "first-scan.complete").exists())
            self.assertFalse((path / "scanning").exists())

    def test_interruption_clears_marker_and_allows_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/first-scan.sh").read_text()
            script = script.replace("/home/admin/stapi-lab", str(path))
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            script = script.replace("/dev/stapi/stfrontend_ioctl", "/dev/null")
            (path / "script").write_text(script)
            (path / "services.jsonl").write_text("")
            fake = path / "python3"
            fake.write_text("#!/bin/sh\nsleep 30\n")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=str(path) + os.pathsep + os.environ["PATH"])
            proc = subprocess.Popen(["sh", path / "script"], env=env, start_new_session=True)
            try:
                for _ in range(100):
                    if (path / "scanning").exists():
                        break
                    time.sleep(0.01)
                self.assertTrue((path / "scanning").exists())
                os.killpg(proc.pid, signal.SIGTERM)
                self.assertNotEqual(proc.wait(timeout=5), 0)
                self.assertFalse((path / "scanning").exists())
                self.assertFalse((path / "first-scan.complete").exists())
                self.assertEqual((path / "services.jsonl").read_text(), "")
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()

    def test_complete_partial_retry_and_preservation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/first-scan.sh").read_text()
            script = script.replace("/home/admin/stapi-lab", str(path))
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            script = script.replace("/dev/stapi/stfrontend_ioctl", "/dev/null")
            (path / "first-scan.sh").write_text(script)
            (path / "services.jsonl").write_text("")
            fake = path / "python3"
            fake.write_text("""#!/bin/sh
if [ "$2" = scan.py ]; then
  test -f scanning || exit 9
  cat sample
  exit "$(cat result)"
fi
cp "$2" "$3"
""")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=str(path) + os.pathsep + os.environ["PATH"])
            def run():
                return subprocess.run(["sh", path / "first-scan.sh"], env=env, check=False)
            (path / "sample").write_text("partial\n")
            (path / "result").write_text("1")
            self.assertEqual(run().returncode, 0)
            self.assertEqual((path / "services.jsonl").read_text(), "partial\n")
            self.assertEqual((path / "first-scan.status").read_text(), "partial\n")
            self.assertTrue((path / "first-scan.complete").exists())
            self.assertFalse((path / "scanning").exists())
            (path / "sample").write_text("replacement\n")
            run()
            self.assertEqual((path / "services.jsonl").read_text(), "partial\n")
            (path / "first-scan.complete").unlink()
            (path / "sample").write_text("")
            run()
            self.assertEqual((path / "services.jsonl").read_text(), "partial\n")
            self.assertFalse((path / "first-scan.complete").exists())
            (path / "sample").write_text("replacement\n")
            (path / "result").write_text("0")
            run()
            self.assertEqual((path / "services.jsonl").read_text(), "replacement\n")
            self.assertTrue((path / "first-scan.complete").exists())
            (path / "sample").write_text("must not scan\n")
            run()
            self.assertEqual((path / "services.jsonl").read_text(), "replacement\n")

    def test_successful_empty_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/first-scan.sh").read_text()
            script = script.replace("/home/admin/stapi-lab", str(path))
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            script = script.replace("/dev/stapi/stfrontend_ioctl", "/dev/null")
            (path / "script").write_text(script)
            (path / "services.jsonl").write_text("")
            fake = path / "python3"
            fake.write_text('#!/bin/sh\nif [ "$2" = scan.py ]; then exit 0; fi\ncp "$2" "$3"\n')
            fake.chmod(0o755)
            env = dict(os.environ, PATH=str(path) + os.pathsep + os.environ["PATH"])
            subprocess.run(["sh", path / "script"], env=env, check=True)
            self.assertEqual((path / "services.jsonl").read_text(), "")
            self.assertTrue((path / "first-scan.complete").exists())


if __name__ == "__main__":
    unittest.main()
