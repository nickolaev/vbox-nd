#!/usr/bin/env python3
"""Verify the recovery login against the guest's loopback interface."""
import socket


def wait_for(connection, marker):
    received = bytearray()
    while marker not in received:
        try:
            part = connection.recv(4096)
        except TimeoutError as error:
            raise RuntimeError(f"telnet timed out before {marker!r}: {received!r}") from error
        if not part:
            raise RuntimeError(f"telnet closed before {marker!r}: {received!r}")
        received.extend(part)
        if len(received) > 65536:
            raise RuntimeError("excessive telnet output")
    return bytes(received)


def connect():
    connection = socket.create_connection(("127.0.0.1", 23), timeout=30)
    connection.settimeout(30)
    return connection


with connect() as connection:
    wait_for(connection, b"login: ")
    connection.sendall(b"admin\r\n")
    wait_for(connection, b"Password: ")
    connection.sendall(b"incorrect-password\r\n")
    wait_for(connection, b"Login incorrect")

with connect() as connection:
    wait_for(connection, b"login: ")
    connection.sendall(b"admin\r\n")
    wait_for(connection, b"Password: ")
    connection.sendall(b"admin\r\n")
    # Wait until login has started the shell before sending a command.
    wait_for(connection, b"$ ")
    connection.sendall(b"printf '\\nTELNET_LOGIN_USER='; id -un\r\n")
    wait_for(connection, b"TELNET_LOGIN_USER=admin")
    connection.sendall(b"exit\r\n")
print("Telnet password rejection and admin login OK", flush=True)
