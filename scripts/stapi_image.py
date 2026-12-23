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


FILES_V26620 = {
    **FILES,
    "lib/libAdptseLib.so": ("libAdptseLib.so", "a735da2567eda47d9a3b36d44107c932bfd01fb247530547395ed3368ec00335"),
    "lib/libics.so": ("libics.so", "cba1c57e629dedd783c6267736cde3c4e41666a5151dfc88960f9bf8a4bc84fa"),
}
BRIDGE_ABIS = b"VJ.2.66,VJ.2.66.20\x00"


def require_v26620_bridge(bridge):
    """Reject a stale cache without executing its SH4 executable on the host."""
    if BRIDGE_ABIS not in bridge.read_bytes():
        raise ValueError("VJ.2.66.20 requires a rebuilt dual-version bridge; run make debian-tuner")


def install(original, root, bridge):
    """Provision firmware-pinned components with an empty channel list."""
    runtime = root / "usr/local/lib/vbox-tv"
    runtime.mkdir(parents=True, exist_ok=True)
    actual = {}
    for source, (name, _) in FILES.items():
        target = runtime / name
        bootstrap.extract(original, source, target)
        actual[source] = (name, hashlib.sha256(target.read_bytes()).hexdigest())
    if actual not in (FILES, FILES_V26620):
        raise ValueError("unexpected or mixed firmware tuner files")
    if actual == FILES_V26620:
        require_v26620_bridge(bridge)
    table = root / "home/httpd/pub/DvbcChannelTable.lst"
    table.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime / "DvbcChannelTable.lst", table)
    (root / "etc/config/aba2030").mkdir(parents=True, exist_ok=True)
    for name in ("run", "start", "stock.sha256", "stock-vj26620.sha256", "tls.cnf"):
        shutil.copyfile(TOOLS / name, runtime / name)
    for name in ("run", "start"):
        (runtime / name).chmod(0o755)
    shutil.copytree(TOOLS / "gateway", runtime / "gateway",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(TOOLS / "web", runtime / "web")
    if not (runtime / "web/avplayer/avplayer.js").is_file():
        index = runtime / "web/index.html"
        index.write_text(index.read_text().replace(
            '<script src="/avplayer/avplayer.js" defer></script>\n', ''))
    shutil.copyfile(bridge, runtime / "bridge")
    (runtime / "bridge").chmod(0o755)
    state = root / "var/lib/vbox-tv"
    state.mkdir(mode=0o700, parents=True)
    (state / "services.jsonl").touch()
    with (root / "etc/inittab").open("a") as out:
        out.write("::respawn:/usr/local/lib/vbox-tv/start\n")
