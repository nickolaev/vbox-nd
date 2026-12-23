"""Drive the persistent SH4 bridge under QEMU with a fresh socket per tune."""
import socket
import struct
import subprocess
import sys


def tune(control, khz, pid, modulation=6, rate=6900):
    client, endpoint = socket.socketpair()
    with client:
        client.settimeout(10)
        with endpoint:
            socket.send_fds(control, [b"T"], [endpoint.fileno()])
        client.sendall(struct.pack("=28I", khz, modulation, rate, 2, 0, pid, *([0] * 22)))
        if khz == 506000:
            assert client.recv(1) == b"", "stale lock on an empty multiplex"
            return
        data = bytearray()
        while len(data) < 376:
            block = client.recv(376 - len(data))
            assert block, "premature end of capture"
            data.extend(block)
        assert data[:3] == b"\x47\x00\x00" and data[188:191] == bytes([0x47, 0, pid])


control, worker = socket.socketpair()
with subprocess.Popen(sys.argv[1:], stdin=worker, stderr=subprocess.PIPE) as bridge:
    worker.close()
    try:
        with control:
            tune(control, 498000, 17)
            tune(control, 506000, 17)
            tune(control, 514000, 33, 4, 6875)
        log = bridge.communicate(timeout=10)[1].splitlines()
    except BaseException:
        bridge.kill()
        sys.stderr.buffer.write(bridge.communicate()[1])
        raise
    assert bridge.returncode == 0 and log.count(b"term 0xff0000") == 1, log
    assert log.count(b"init 0xff0000") == 1 and log.count(b"close 0xff0000") == 2, log
