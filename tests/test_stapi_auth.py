"""Gateway authentication tests. Set VBOX_TEST_PAM=1 to run disposable Debian tests."""
from contextlib import ExitStack
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

STAPI = Path(__file__).resolve().parents[1] / "tools/stapi"
sys.path.insert(0, str(STAPI))
from gateway import auth


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.auth = auth.Auth()
        self.peer = "192.0.2.1"
        self.old = "initial password"
        self.new = "replacement password"
        self.state = (self.old.encode(), True)
        self.changed = (self.new.encode(), False)
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.account = stack.enter_context(patch.object(auth, "account", return_value=self.state))
        self.matches = stack.enter_context(patch.object(auth, "matches", side_effect=lambda a, b: a == b))
        self.change = stack.enter_context(patch.object(auth, "change_expired", return_value=True))

    def test_web_first_then_ssh_uses_new_password(self):
        self.assertEqual(self.auth.login(self.peer, self.old), (409, None))
        self.assertEqual(self.auth.login(self.peer, self.old, self.new, session=False), (409, None))
        self.change.assert_not_called()
        self.account.side_effect = [self.state, self.changed]
        status, token = self.auth.login(self.peer, self.old, self.new)
        self.assertEqual(status, 200)
        self.change.assert_called_once_with(self.old.encode(), self.new.encode())
        self.account.side_effect = None
        self.account.return_value = self.changed
        self.assertTrue(self.auth.valid(token))
        self.assertEqual(self.auth.login(self.peer, self.old), (401, None))
        self.assertEqual(self.auth.login(self.peer, self.new, session=False), (200, None))

    def test_ssh_first_skips_change_and_rejects_stale_form(self):
        self.account.return_value = self.changed
        self.assertEqual(self.auth.login(self.peer, self.new)[0], 200)
        self.assertEqual(self.auth.login(self.peer, self.new, self.old), (401, None))
        self.change.assert_not_called()

    def test_racing_ssh_change_cannot_issue_session(self):
        for state in (None, self.state, (b"other password", False)):
            with self.subTest(state=state):
                self.account.side_effect = [self.state, state]
                self.assertEqual(self.auth.login(self.peer, self.old, self.new), (401, None))
        self.account.side_effect = [self.changed, (b"other password", False)]
        self.assertEqual(self.auth.login(self.peer, self.new), (401, None))
        self.assertFalse(self.auth.sessions)

    def test_invalid_replacements_and_pam_failure(self):
        for value in (self.old, "short", "é" * 65, "contains a\nnewline", "bad\0password", 42):
            with self.subTest(value=value):
                self.assertEqual(self.auth.login(self.peer, self.old, value), (422, None))
        self.change.assert_not_called()
        self.change.return_value = False
        self.assertEqual(self.auth.login(self.peer, self.old, self.new), (422, None))
        self.assertFalse(self.auth.sessions)

    def test_rate_limit_per_peer_expires(self):
        with patch.object(auth.time, "monotonic", return_value=100) as clock:
            for _ in range(5):
                self.assertEqual(self.auth.login(self.peer, "wrong"), (401, None))
            self.assertEqual(self.auth.login(self.peer, self.old), (429, None))
            self.assertEqual(self.matches.call_count, 5)
            self.assertEqual(self.auth.login("192.0.2.2", self.old), (409, None))
            clock.return_value += 61
            self.assertEqual(self.auth.login(self.peer, self.old), (409, None))

    def test_vlc_password_bound_to_session_peer_and_account(self):
        self.account.return_value = self.changed
        with patch.object(auth.time, "monotonic", return_value=100) as clock:
            owner = self.auth.login(self.peer, self.new)[1]
            self.assertIsNone(self.auth.issue_vlc("unknown", self.peer))
            old = self.auth.issue_vlc(owner, self.peer)
            password = self.auth.issue_vlc(owner, self.peer)
            self.assertIsNone(self.auth.vlc_owner(self.peer, old))
            self.assertIsNone(self.auth.vlc_owner("192.0.2.2", password))
            self.assertIsNone(self.auth.vlc_owner(self.peer, self.new))
            self.assertIsNone(self.auth.vlc_owner(self.peer, owner))
            self.assertFalse(self.auth.valid(password))
            self.assertEqual(self.auth.vlc_owner(self.peer, password), owner)
            self.assertEqual(self.matches.call_count, 1)
            clock.return_value += auth.LIFETIME
            self.assertIsNone(self.auth.vlc_owner(self.peer, password))
            for state in (None, self.state, (b"other", False)):
                owner = self.auth.login(self.peer, self.new)[1]
                password = self.auth.issue_vlc(owner, self.peer)
                self.account.return_value = state
                self.assertIsNone(self.auth.vlc_owner(self.peer, password))
                self.account.return_value = self.changed
                self.assertIsNone(self.auth.vlc_owner(self.peer, password))

    def test_sessions_revoked_on_logout_expiry_or_account_change(self):
        self.account.return_value = self.changed
        with patch.object(auth.time, "monotonic", return_value=100) as clock:
            logout, expired, changed = [self.auth.login(self.peer, self.new)[1] for _ in range(3)]
            self.auth.logout(logout)
            self.assertFalse(self.auth.valid(logout))
            self.assertTrue(self.auth.valid(changed))
            self.account.return_value = (b"changed over SSH", False)
            self.assertFalse(self.auth.valid(changed))
            self.account.return_value = self.changed
            self.assertFalse(self.auth.valid(changed))
            clock.return_value += auth.LIFETIME
            self.assertFalse(self.auth.valid(expired))
            self.assertFalse(self.auth.sessions)


class ShadowTests(unittest.TestCase):
    def test_shadow_states(self):
        for row, expected in [
            ("root:$x:1:0:99999:7:::", None),
            ("admin:!$x:1:0:99999:7:::", None),
            ("admin::1:0:99999:7:::", None),
            ("admin:$x:1:0:99999:7::100:", None),
            ("admin:$x:1:0:10:7:::", None),
            ("admin:$x:0:0:99999:7:::", (b"$x", True)),
            ("admin:$x:90:0:99999:7:::", (b"$x", False)),
        ]:
            with self.subTest(row=row), patch.object(auth.time, "time", return_value=100 * 86400), \
                    patch.object(Path, "open", return_value=io.StringIO(row + "\n")):
                self.assertEqual(auth.account(), expected)

    @unittest.skipUnless(os.environ.get("VBOX_TEST_PAM") == "1", "requires local vbox-nd-debian image")
    def test_disposable_debian_pam(self):
        # Only the disposable container ever runs account-management commands.
        subprocess.run(["docker", "run", "--rm", "--network", "none", "--pull=never",
                        "-v", f"{STAPI}:/stapi:ro", "-w", "/stapi", "-i",
                        "vbox-nd-debian", "python3", "-B", "-"], check=True, timeout=90,
                       text=True, input="""
import subprocess
from gateway.auth import Auth, account, matches
subprocess.run(["useradd", "-m", "-U", "admin"], check=True)
def reset():
    subprocess.run(["chpasswd"], input=b"admin:admin\\n", check=True)
    subprocess.run(["passwd", "-e", "admin"], check=True)
    assert account()[1]
reset()
auth = Auth()
assert auth.login("peer", "admin") == (409, None)
status, token = auth.login("peer", "admin", "Tidal-morning-483!")
assert status == 200 and auth.valid(token)
hashed, expired = account()
assert not expired and matches(b"Tidal-morning-483!", hashed)
reset()
assert not auth.valid(token)
# Exercise the system password path independently, as an SSH login would.
subprocess.run(["passwd"], user="admin", group="admin", extra_groups=[],
               input=b"admin\\nSummer-breeze-590!\\nSummer-breeze-590!\\n",
               start_new_session=True, check=True)
assert auth.login("peer", "Summer-breeze-590!")[0] == 200
assert auth.login("peer", "admin") == (401, None)
""")


if __name__ == "__main__":
    unittest.main()
