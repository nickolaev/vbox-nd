"""Authenticate the image's single local account and issue revocable sessions."""
import ctypes
from dataclasses import dataclass
import hashlib
import hmac
from pathlib import Path
import secrets
import subprocess
import threading
import time

LIFETIME = 8 * 3600


def account():
    """Return the usable Debian shadow hash and force-change flag, or fail closed."""
    with Path("/etc/shadow").open(encoding="ascii") as shadow:
        for line in shadow:
            if not line.startswith("admin:"):
                continue
            _, hashed, changed, _, maximum, _, _, expiry, _ = line.rstrip("\n").split(":")
            today = int(time.time() // 86400)
            if (not hashed.startswith("$") or (expiry and today >= int(expiry))
                    or (changed not in ("", "0") and maximum
                        and today > int(changed) + int(maximum))):
                return None
            return hashed.encode(), changed == "0"
    return None


def matches(password, hashed):
    # Debian's libxcrypt understands the installed yescrypt hashes. crypt() has
    # static storage, so callers serialize this operation along with passwd.
    crypt = ctypes.CDLL("libcrypt.so.1").crypt
    crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    crypt.restype = ctypes.c_char_p
    result = crypt(password, hashed)
    return bool(result) and hmac.compare_digest(result, hashed)


def change_expired(old, new):
    # Run as admin, so PAM checks the old password again, including if an SSH
    # change raced this request. -k restricts updates to expired passwords.
    return subprocess.run(
        ["/usr/bin/passwd", "-k"], user="admin", group="admin", extra_groups=[],
        input=b"\n".join((old, new, new, b"")), stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, timeout=30,
    ).returncode == 0


def password_bytes(value):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return b""
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        return b""


@dataclass
class Session:
    expires: float
    state: tuple
    vlc_peer: str = ""
    vlc_digest: bytes = b""


class Auth:
    def __init__(self):
        self.sessions = {}
        self.lock = threading.Lock()
        self.verify_lock = threading.Lock()
        self.failures = {}

    def login(self, peer, password, new=None, *, session=True):
        """Authenticate serially to bound password hashing on the SH4."""
        with self.verify_lock:
            now = time.monotonic()
            self.failures = {ip: hits for ip, hits in self.failures.items() if hits[-1] > now - 60}
            hits = [t for t in self.failures.get(peer, []) if t > now - 60]
            if len(hits) >= 5 or len(self.failures) >= 128:
                return 429, None
            state = account()
            old = password_bytes(password)
            if not state or not 1 <= len(old) <= 511 or not matches(old, state[0]):
                self.failures[peer] = hits + [now]
                return 401, None
            self.failures.pop(peer, None)
            if state[1]:
                if new is None or not session:
                    return 409, None
                replacement = password_bytes(new)
                if not 12 <= len(replacement) <= 128 or replacement == old:
                    return 422, None
                if not change_expired(old, replacement):
                    return 422, None
                state = account()
                if not state or state[1] or not matches(replacement, state[0]):
                    return 401, None
            elif new is not None or account() != state:
                return 401, None
            if not session:
                return 200, None
            token = secrets.token_urlsafe(32)
            with self.lock:
                while len(self.sessions) >= 16:
                    self.sessions.pop(next(iter(self.sessions)))
                self.sessions[token] = Session(now + LIFETIME, state)
            return 200, token

    def _session(self, token):
        # Caller holds lock. Both web and VLC check the current shadow state.
        item = self.sessions.get(token)
        if item and item.expires > time.monotonic() and item.state == account():
            return item
        self.sessions.pop(token, None)
        return None

    def valid(self, token):
        with self.lock:
            return self._session(token) is not None

    def issue_vlc(self, token, peer):
        with self.lock:
            item = self._session(token)
            if not item:
                return None
            # Only random 256-bit credentials use this path. The admin
            # password always goes through the system password hash.
            password = secrets.token_urlsafe(32)
            item.vlc_peer = peer
            item.vlc_digest = hashlib.sha256(password.encode()).digest()
            return password

    def vlc_owner(self, peer, password):
        digest = hashlib.sha256(password.encode()).digest()
        with self.lock:
            for token, item in self.sessions.items():
                if item.vlc_peer == peer and hmac.compare_digest(item.vlc_digest, digest):
                    return token if self._session(token) else None
        return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)
