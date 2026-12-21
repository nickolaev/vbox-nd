"""Prepare trusted, local fixtures for SH4 scanner and FAT replay."""
import hashlib
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / "scripts"))
from firmware import ORIGINAL_SHA256, split_multi, unpack_image
from usb import boot_image, file_name, make_script

update, build = map(Path, sys.argv[1:3])
data = update.read_bytes()
if hashlib.sha256(data).hexdigest() != ORIGINAL_SHA256:
    raise ValueError("unsupported update")
loader = unpack_image(split_multi(data)[0])[1]
if hashlib.sha256(loader).hexdigest() != "17e6e4b932d159aca1a750b9a64a9cbf0cd8bba6e2c2e8ee03a5d2dac3850d79":
    raise ValueError("unexpected loader")
kernel = (build / "extracted/kernel.img").read_bytes()
root = boot_image(build)
(build / "qemu").mkdir(exist_ok=True)
(build / "qemu/loader.bin").write_bytes(loader)
marker = build / "file-root.txt"
folder = file_name(marker.read_bytes()) if marker.is_file() else "MAINSSH"
script = make_script(kernel, root.read_bytes(), folder)
if marker.is_file() and (build / "candidate.img").read_bytes() != script:
    raise ValueError("candidate script does not match boot images")
(build / "qemu/script.img").write_bytes(script)
(build / "qemu/folder").write_text(folder)
print(root)
