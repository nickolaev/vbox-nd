"""Exercise channel selection and player cleanup without a browser or tuner."""
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class WebPlayerTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_fast_player(self):
        subprocess.run(['node', str(ROOT / 'tests/fast_player_test.js'),
                        str(ROOT / 'tools/stapi/web')], check=True, timeout=10)

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_channel_selection_and_cleanup(self):
        subprocess.run(['node', str(ROOT / 'tests/web_player_test.js'),
                        str(ROOT / 'tools/stapi/web/app.js')], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
