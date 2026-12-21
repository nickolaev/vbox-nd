"""The kernel downloader must validate content before publishing it."""
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import fetch_kernel


class FetchKernel(unittest.TestCase):
    def test_hash_and_no_overwrite(self):
        data = b"fixture"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "kernel.tar.xz"
            with patch.object(fetch_kernel, "SHA256", hashlib.sha256(data).hexdigest()), \
                    patch.object(fetch_kernel.urllib.request, "urlopen", return_value=io.BytesIO(data)):
                fetch_kernel.fetch(target)
                self.assertEqual(target.read_bytes(), data)
                with self.assertRaises(FileExistsError):
                    fetch_kernel.fetch(target)

    def test_bad_hash_leaves_no_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "kernel.tar.xz"
            with patch.object(fetch_kernel.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    fetch_kernel.fetch(target)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
