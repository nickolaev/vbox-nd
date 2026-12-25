"""Exercise buffered tune, ready, stream and rejection through the SH4 bridge."""
import socket
import struct
import subprocess
import sys
import time


def command(control, tag, words):
    client, endpoint = socket.socketpair()
    client.settimeout(4)
    try:
        client.sendall(struct.pack(f"={len(words)}I", *words))
        with endpoint:
            socket.send_fds(control, [tag], [endpoint.fileno()])
    except BaseException:
        client.close()
        raise
    return client


def reply(control, tag, words):
    with command(control, tag, words) as client:
        return client.recv(1)


def configuration(tuner):
    words = [tuner, 602000 + tuner * 8000, 6, 6900, 4]
    for j in range(4):
        sid, pmt = 10 + tuner * 10 + j, 100 + tuner * 10 + j
        video = pmt + 100
        words += [sid, pmt, video, video, 27 if j else 2, 3,
                  0, pmt, video, *([0] * 21)]
    return words


def verify_stream(control, tuner, j):
    sid, pmt = 10 + tuner * 10 + j, 100 + tuner * 10 + j
    video = pmt + 100
    with command(control, b"S", [tuner, sid]) as client:
        data = bytearray()
        while len(data) < 5 * 188:
            block = client.recv(5 * 188 - len(data))
            assert block, "premature buffered stream EOF"
            data.extend(block)
    packets = [data[i:i + 188] for i in range(0, len(data), 188)]
    assert all(packet[0] == 0x47 for packet in packets)
    pids = [((packet[1] & 31) << 8) | packet[2] for packet in packets]
    assert pids == [0, pmt, video, video, video], pids
    assert int.from_bytes(packets[0][13:15], "big") == sid
    assert packets[2][5] == 0x90  # discontinuity + PCR prefix
    payload = packets[3][5 + packets[3][4]:]
    assert payload.startswith(b"\0\0\1\xe0")
    assert (b"\0\0\1\x65" if j else b"\0\0\1\xb3") in payload


control, worker = socket.socketpair()
with subprocess.Popen(sys.argv[1:], stdin=worker, stderr=subprocess.PIPE) as bridge:
    worker.close()
    try:
        with control:
            invalid = configuration(0)
            invalid[4] = 5
            assert reply(control, b"C", invalid) == b"0"
            assert reply(control, b"C", configuration(0)) == b"1"
            assert reply(control, b"C", configuration(1)) == b"1"
            assert reply(control, b"C", configuration(0)) == b"0"
            assert reply(control, b"R", [3, 10]) == b"0"
            assert reply(control, b"X", [0, 10]) == b""
            assert reply(control, b"S", [0, 99]) == b""
            for j in range(4):
                for tuner in range(2):
                    deadline = time.monotonic() + 2
                    while reply(control, b"R", [tuner, 10 + tuner * 10 + j]) != b"1":
                        assert time.monotonic() < deadline, "buffer never ready"
                        time.sleep(.005)
                    verify_stream(control, tuner, j)
                    assert reply(control, b"F", [tuner, 10 + tuner * 10 + j, 200 + tuner * 10 + j]) == b""
        log = bridge.communicate(timeout=10)[1].splitlines()
    except BaseException:
        bridge.kill()
        sys.stderr.buffer.write(bridge.communicate()[1])
        raise
    assert bridge.returncode == 0, log
    assert log.count(b"init 0xff0000") == log.count(b"term 0xff0000") == 1, log
    assert log.count(b"close 0xff0000") == log.count(b"unregister 0xff0000") == 2, log
