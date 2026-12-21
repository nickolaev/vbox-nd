import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import firmware
import usb


def image(kind, payload):
    fields = [0x27051956, 0, 0, len(payload), 0, 0, zlib.crc32(payload),
              5, 9, kind, 0, b"test"]
    fields[1] = zlib.crc32(firmware.HEADER.pack(*fields))
    return firmware.HEADER.pack(*fields) + payload


class Images(unittest.TestCase):
    def test_header_and_payload_corruption_rejected(self):
        original = image(2, b"kernel")
        firmware.unpack_image(original)
        for offset in (5, 65):
            damaged = bytearray(original)
            damaged[offset] ^= 1
            with self.assertRaises(ValueError):
                firmware.unpack_image(damaged)

    def test_script_uses_new_usb_checksums_and_original_fallback(self):
        kernel, root = image(2, b"kernel"), image(3, b"root")
        script_image = usb.make_script(kernel, root)
        fields, payload = firmware.unpack_image(script_image)
        self.assertEqual(fields[9], 6)
        script = payload[8:].decode()
        first, fallback = script.split("fi; if mw.b", 1)
        for part in (kernel, root):
            self.assertIn(f"{zlib.crc32(part):08x}", first)
        self.assertIn("30d96c57", fallback)
        self.assertIn("vbox.boot=MAINSSH", first)
        self.assertIn("vbox.boot=NAND", fallback)

    def test_rejects_bad_type(self):
        with self.assertRaises(ValueError):
            usb.validate(image(3, b"root"), 2)


if __name__ == "__main__":
    unittest.main()
