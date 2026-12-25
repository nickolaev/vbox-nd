import array
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('node'), 'ffmpeg and node required')
class MP2Test(unittest.TestCase):
    def test_reference_pcm_and_chunk_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for bitrate in (192, 256):
                with self.subTest(bitrate=bitrate):
                    encoded, reference, decoded = (path / name for name in ('audio.mp2', 'ref.pcm', 'out.pcm'))
                    subprocess.run([
                        'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                        'aevalsrc=0.25*sin(2*PI*997*t)+0.05*sin(2*PI*6000*t)|'
                        '0.2*sin(2*PI*523*t)+0.05*sin(2*PI*8000*t):s=48000:d=0.4',
                        '-c:a', 'mp2', '-b:a', f'{bitrate}k', '-f', 'mp2', '-y', str(encoded),
                    ], check=True)
                    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(encoded), '-f', 'f32le', '-y', str(reference)], check=True)
                    subprocess.run(['node', str(ROOT / 'tests/mp2_test.js'), str(encoded), str(decoded)], check=True)
                    expected, actual = array.array('f'), array.array('f')
                    expected.frombytes(reference.read_bytes())
                    actual.frombytes(decoded.read_bytes())
                    self.assertEqual(len(expected), len(actual))
                    error = math.sqrt(sum((a - b) ** 2 for a, b in zip(expected, actual)) / len(actual))
                    signal = math.sqrt(sum(a * a for a in expected) / len(expected))
                    self.assertLess(error / signal, 0.001)


if __name__ == '__main__':
    unittest.main()
