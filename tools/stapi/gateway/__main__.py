"""Start the appliance with a per-installation TLS key and certificate."""
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import threading

from .device import Device
from .server import Server


def context(state, hostname):
    pem = state / "gateway.pem"
    if not pem.exists():
        temp = state / "gateway.pem.new"
        # OpenSSL writes certificate and key to separate files. Publish them as
        # one unit so a power cut cannot leave a mismatched pair.
        result = subprocess.run([
            "/usr/bin/openssl", "req", "-new", "-x509", "-nodes", "-days", "3650",
            "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-subj", f"/CN={hostname}", "-addext",
            f"subjectAltName=DNS:{hostname},DNS:localhost,IP:127.0.0.1",
            "-keyout", temp], stdout=subprocess.PIPE, check=True)
        temp.chmod(0o600)
        with temp.open("ab") as out:
            out.write(result.stdout)
        temp.replace(pem)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(pem)
    return tls


def reboot():
    subprocess.run(["/sbin/reboot"], start_new_session=True, check=True)


def main():
    state = Path("/var/lib/vbox-tv")
    hostname = socket.gethostname()
    device = Device(state)
    with Server(("0.0.0.0", 8080), device, f"https://{hostname}:8080", context(state, hostname),
                reboot=reboot) as server:
        def stop(*_):
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        device.first_scan()
        try:
            server.serve_forever()
        finally:
            device.tuner.close()


if __name__ == "__main__":
    main()
