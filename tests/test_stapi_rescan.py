import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RescanTests(unittest.TestCase):
    def test_partial_scan_keeps_catalogue_and_clears_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/full-scan.sh").read_text()
            script = script.replace("/dev/stapi/stfrontend_ioctl", "/dev/null")
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            (path / "full-scan.sh").write_text(script)
            (path / "services.jsonl").write_text("existing\n")
            fake = path / "python3"
            fake.write_text("""#!/bin/sh
if [ "$2" = scan.py ]; then
    test -f scanning || exit 9
    echo partial
    exit 1
fi
cp "$2" "$3"
""")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=str(path) + os.pathsep + os.environ["PATH"])
            subprocess.run(["sh", path / "full-scan.sh"], env=env, check=True)
            self.assertEqual((path / "services.jsonl").read_text(), "existing\n")
            self.assertEqual((path / "first-scan.status").read_text(), "partial\n")
            self.assertFalse((path / "scanning").exists())

    def test_existing_scan_marker_is_not_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            script = (ROOT / "tools/stapi/full-scan.sh").read_text()
            script = script.replace("/dev/stapi/stfrontend_ioctl", "/dev/null")
            script = script.replace("/run/vbox-stapi-scanning", str(path / "scanning"))
            (path / "full-scan.sh").write_text(script)
            (path / "scanning").write_text("other")
            result = subprocess.run(["sh", path / "full-scan.sh"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((path / "scanning").read_text(), "other")


if __name__ == "__main__":
    unittest.main()
