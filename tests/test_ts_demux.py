from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'node required')
class TSDemuxTest(unittest.TestCase):
    def test_streaming_boundaries(self):
        root = Path(__file__).resolve().parents[1]
        subprocess.run(['node', str(root / 'tests/ts_demux_test.js')], check=True)
