"""Exercise smoke detection against a fake QEMU process."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SYSTEM = Path(__file__).resolve().parents[1] / "tools/system"


class SystemSmoke(unittest.TestCase):
    def run_fake(self, output):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            executable = path / "qemu-system-sh4"
            executable.write_text(
                "#!" + sys.executable + "\n"
                "import sys, time\n"
                f"sys.stdout.buffer.write({output!r})\n"
                "sys.stdout.buffer.flush()\n"
                "time.sleep(10)\n"
            )
            executable.chmod(0o755)
            kernel, root = path / "kernel", path / "root"
            kernel.touch()
            root.touch()
            env = dict(os.environ, PATH=f"{temp}{os.pathsep}{os.environ['PATH']}")
            return subprocess.run(
                [sys.executable, str(SYSTEM / "smoke.py"), str(kernel), str(root)],
                env=env, capture_output=True, timeout=8,
            )

    def test_guest_output_proves_shell_ran(self):
        result = self.run_fake(
            b"Kernel command line: init=/bin/sh -- -c printf VBOX_%s ND_R2D_SHELL_OK\n"
            b"Run /bin/sh as init process\nVBOX_ND_R2D_SHELL_OK"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"PASS", result.stdout)

    def test_panic_fails_immediately_even_after_init(self):
        result = self.run_fake(
            b"Run /bin/sh as init process\n"
            b"Kernel panic - not syncing: Attempted to kill init!"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"guest kernel panic", result.stderr)

    def test_panic_after_marker_is_not_a_pass(self):
        result = self.run_fake(
            b"Run /bin/sh as init process\nVBOX_ND_R2D_SHELL_OK"
            b"Kernel panic - not syncing: Attempted to kill init!"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"PASS", result.stdout)



if __name__ == "__main__":
    unittest.main()
