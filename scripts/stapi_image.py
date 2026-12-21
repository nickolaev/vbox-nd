"""Install the optional, locally supplied VBox tuner runtime."""
import hashlib
import shutil
from pathlib import Path

import bootstrap

TOOLS = Path(__file__).resolve().parents[1] / "tools/stapi"
FILES = {
    "lib/libAdptseLib.so": ("libAdptseLib.so", "bc2693e1752086f5931190cf51a92bbdc0dd9d67314e0f71d41155fc6b60827f"),
    "lib/libics.so": ("libics.so", "3378bcd3bef49602c3de79fea98d1157897d056a877e64d58ebac6109c02e442"),
    "lib/libmme.so": ("libmme.so", "1e2831ce060d7ba1a591ac92e1c6857fef49fd49503b715f2e4947c5a240cc96"),
    "home/httpd/dvbcChnlsList/DvbcChannelTable.lst": ("DvbcChannelTable.lst", "fc91196f2dcc5d8affb55c581f483c006d2dc11d6bc063fb8b8430edbc4cd268"),
}


def install(original, root, bridge, hostname):
    """Provision firmware-pinned components with an empty channel list."""
    runtime = root / "home/admin/stapi-lab"
    runtime.mkdir(parents=True, exist_ok=True)
    for source, (name, digest) in FILES.items():
        target = runtime / name
        bootstrap.extract(original, source, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError(f"unexpected firmware tuner file {source}")
    table = root / "home/httpd/pub/DvbcChannelTable.lst"
    table.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime / "DvbcChannelTable.lst", table)
    (root / "etc/config/aba2030").mkdir(parents=True, exist_ok=True)
    for name in ("run", "scan.py", "service.py", "browser_ts.py", "stock.sha256", "full-scan.sh", "first-scan.sh", "publish-scan.py"):
        shutil.copyfile(TOOLS / name, runtime / name)
    for name in ("run", "full-scan.sh", "first-scan.sh"):
        (runtime / name).chmod(0o755)
    shutil.copytree(TOOLS / "web", runtime / "web")
    if not (runtime / "web/avplayer/avplayer.js").is_file():
        index = runtime / "web/index.html"
        index.write_text(index.read_text().replace(
            '<script src="/avplayer/avplayer.js" defer></script>\n', ''))
    shutil.copyfile(bridge, runtime / "bridge")
    (runtime / "bridge").chmod(0o755)
    (runtime / "services.jsonl").write_text("")
    launcher = runtime / "service-run"
    launcher.write_text("#!/bin/sh\ncd /home/admin/stapi-lab || exit 1\n"
                        f"exec /usr/bin/python3 -u service.py --channels services.jsonl --base-url http://{hostname}:8080 --tuner 0 >>service.log 2>&1\n")
    launcher.chmod(0o755)
    with (root / "etc/inittab").open("a") as out:
        out.write("::respawn:/home/admin/stapi-lab/service-run\n")
        out.write("::once:/home/admin/stapi-lab/first-scan.sh\n")
