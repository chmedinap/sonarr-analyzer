"""
Unit tests for authentication module.
Tests user creation, login, password hashing, activation and deletion.
"""

import hashlib
import os
import sqlite3
import sys
import threading
import unittest
import unittest.mock
from datetime import datetime, timedelta
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sonarr_analyzer.auth import LOCKOUT_MINUTES, MAX_FAILED_ATTEMPTS, UserManager  # noqa: E402


class TestUserManager(unittest.TestCase):
    """Test cases for UserManager class."""

    def setUp(self):
        self.test_db = "test_users_temp.db"
        self.manager = UserManager(self.test_db)

    def tearDown(self):
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.test_db + suffix):
                os.remove(self.test_db + suffix)

    def test_create_user(self):
        success, msg = self.manager.create_user("admin", "admin12345")
        self.assertTrue(success)
        self.assertIn("created successfully", msg)

        user = self.manager.get_user_by_username("admin")
        self.assertIsNotNone(user)
        self.assertEqual(user["username"], "admin")
        self.assertTrue(user["is_active"])
        self.assertNotIn("role", user)

    def test_usernames_cannot_carry_markdown(self):
        """Usernames are shown to every user; Markdown in them would load images or links."""
        for name in (
            "![x](http://evil.example/p.png)",
            "[click](http://evil)",
            "bob smith",
            "a*b*c",
        ):
            success, msg = self.manager.create_user(name, "password123")
            self.assertFalse(success, name)
            self.assertIn("letters, numbers", msg)

    def test_usernames_allow_any_letters_digits_and_email_shapes(self):
        for name in ("josé", "ana.maría-2", "user_1", "me@example.com"):
            success, msg = self.manager.create_user(name, "password123")
            self.assertTrue(success, f"{name}: {msg}")

    def test_password_too_short(self):
        success, msg = self.manager.create_user("test", "short")
        self.assertFalse(success)
        self.assertIn("at least 8 characters", msg)

    def test_username_too_short(self):
        success, msg = self.manager.create_user("ab", "password123")
        self.assertFalse(success)
        self.assertIn("at least 3 characters", msg)

    def test_duplicate_username(self):
        self.manager.create_user("user1", "password123")
        success, msg = self.manager.create_user("user1", "password456")
        self.assertFalse(success)
        self.assertIn("already exists", msg)

    def test_authenticate_correct_password(self):
        self.manager.create_user("testuser", "testpass123")

        success, user, msg = self.manager.authenticate("testuser", "testpass123")
        self.assertTrue(success)
        self.assertEqual(user["username"], "testuser")

    def test_authenticate_wrong_password(self):
        self.manager.create_user("testuser", "testpass123")

        success, user, msg = self.manager.authenticate("testuser", "wrongpass")
        self.assertFalse(success)
        self.assertIsNone(user)
        self.assertIn("Invalid", msg)

    def test_authenticate_nonexistent_user(self):
        success, user, msg = self.manager.authenticate("nouser", "password123")
        self.assertFalse(success)
        self.assertIsNone(user)

    def test_password_hashing(self):
        self.manager.create_user("hashtest", "mypassword")

        conn = sqlite3.connect(self.test_db)
        stored_hash = conn.execute(
            "SELECT password_hash FROM users WHERE username = ?", ("hashtest",)
        ).fetchone()[0]
        conn.close()

        self.assertNotEqual(stored_hash, "mypassword")
        self.assertTrue(stored_hash.startswith("$2b$"))

    def test_has_users(self):
        self.assertFalse(self.manager.has_users())
        self.manager.create_user("user1", "password123")
        self.assertTrue(self.manager.has_users())

    def test_list_users(self):
        self.manager.create_user("user1", "password123")
        self.manager.create_user("user2", "password456")

        usernames = [u["username"] for u in self.manager.list_users()]
        self.assertCountEqual(usernames, ["user1", "user2"])

    def test_get_user_by_id(self):
        self.manager.create_user("testuser", "password123")
        user_id = self.manager.get_user_by_username("testuser")["id"]

        user = self.manager.get_user(user_id)
        self.assertEqual(user["username"], "testuser")

    def test_update_password(self):
        self.manager.create_user("testuser", "oldpass123")
        user = self.manager.get_user_by_username("testuser")

        success, msg = self.manager.update_password(user["id"], "newpass456")
        self.assertTrue(success)
        self.assertFalse(self.manager.authenticate("testuser", "oldpass123")[0])
        self.assertTrue(self.manager.authenticate("testuser", "newpass456")[0])

    def test_delete_user(self):
        self.manager.create_user("keeper", "password123")
        self.manager.create_user("todelete", "password123")
        user = self.manager.get_user_by_username("todelete")

        success, msg = self.manager.delete_user(user["id"])
        self.assertTrue(success)
        self.assertIsNone(self.manager.get_user_by_username("todelete"))

    def test_cannot_delete_last_active_user(self):
        self.manager.create_user("only", "password123")
        only = self.manager.get_user_by_username("only")

        success, msg = self.manager.delete_user(only["id"])
        self.assertFalse(success)
        self.assertIn("last active user", msg)

    def test_deactivated_user_cannot_login(self):
        self.manager.create_user("keeper", "password123")
        self.manager.create_user("blocked", "password123")
        blocked = self.manager.get_user_by_username("blocked")

        success, _ = self.manager.set_active(blocked["id"], False)
        self.assertTrue(success)
        success, user, msg = self.manager.authenticate("blocked", "password123")
        self.assertFalse(success)
        self.assertIn("disabled", msg)

        self.manager.set_active(blocked["id"], True)
        self.assertTrue(self.manager.authenticate("blocked", "password123")[0])

    def test_disabled_account_is_not_revealed_without_its_password(self):
        self.manager.create_user("keeper", "password123")
        self.manager.create_user("blocked", "password123")
        self.manager.set_active(self.manager.get_user_by_username("blocked")["id"], False)

        _, _, wrong = self.manager.authenticate("blocked", "wrong-password")
        _, _, unknown = self.manager.authenticate("nobody", "wrong-password")

        self.assertEqual(wrong, "Invalid username or password")
        self.assertEqual(wrong, unknown)

    def test_cannot_deactivate_last_active_user(self):
        self.manager.create_user("only", "password123")
        only = self.manager.get_user_by_username("only")

        success, msg = self.manager.set_active(only["id"], False)
        self.assertFalse(success)
        self.assertTrue(self.manager.get_user(only["id"])["is_active"])

    # --- Login lockout -----------------------------------------------------

    def _fail(self, username, times):
        for _ in range(times):
            self.manager.authenticate(username, "wrong-password")

    def test_lockout_after_repeated_failures(self):
        self.manager.create_user("target", "password123")
        self._fail("target", MAX_FAILED_ATTEMPTS)

        success, _, msg = self.manager.authenticate("target", "password123")
        self.assertFalse(success)
        self.assertIn("Too many failed attempts", msg)
        self.assertIsNotNone(self.manager.get_user_by_username("target")["locked_until"])

    def test_lock_expires(self):
        self.manager.create_user("target", "password123")
        self._fail("target", MAX_FAILED_ATTEMPTS)
        past = (datetime.now() - timedelta(seconds=1)).isoformat()
        conn = sqlite3.connect(self.test_db)
        conn.execute("UPDATE users SET locked_until=?", (past,))
        conn.commit()
        conn.close()

        self.assertTrue(self.manager.authenticate("target", "password123")[0])

    def test_lock_runs_out_on_its_own(self):
        """5 failures lock the account at the 5th; once LOCKOUT_MINUTES pass, the right
        password works again without anyone touching the database."""
        self.manager.create_user("target", "password123")
        self._fail("target", MAX_FAILED_ATTEMPTS)
        later = datetime.now() + timedelta(minutes=LOCKOUT_MINUTES + 1)

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return later

        with unittest.mock.patch("sonarr_analyzer.auth.datetime", Later):
            success, _, msg = self.manager.authenticate("target", "password123")

        self.assertTrue(success, msg)

    def test_successful_login_resets_failure_count(self):
        self.manager.create_user("target", "password123")
        self._fail("target", MAX_FAILED_ATTEMPTS - 1)
        self.assertTrue(self.manager.authenticate("target", "password123")[0])
        self._fail("target", MAX_FAILED_ATTEMPTS - 1)
        self.assertTrue(self.manager.authenticate("target", "password123")[0])

    def test_password_reset_unlocks_account(self):
        self.manager.create_user("target", "password123")
        self._fail("target", MAX_FAILED_ATTEMPTS)
        user = self.manager.get_user_by_username("target")

        self.manager.update_password(user["id"], "newpassword1")
        self.assertIsNone(self.manager.get_user(user["id"])["locked_until"])
        self.assertTrue(self.manager.authenticate("target", "newpassword1")[0])

    def test_parallel_wrong_passwords_still_lock_the_account(self):
        self.manager.create_user("target", "password123")
        barrier = threading.Barrier(20)
        messages = []

        def guess(i, barrier, messages):
            barrier.wait()
            messages.append(UserManager(self.test_db).authenticate("target", f"wrong{i}")[2])

        threads = [threading.Thread(target=guess, args=(i, barrier, messages)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        checked = sum(m == "Invalid username or password" for m in messages)
        self.assertLessEqual(checked, MAX_FAILED_ATTEMPTS)
        success, _, msg = self.manager.authenticate("target", "password123")
        self.assertFalse(success)
        self.assertIn("Too many failed attempts", msg)

    def test_database_errors_do_not_leak_into_the_sign_in_message(self):
        self.manager.create_user("target", "password123")
        with unittest.mock.patch(
            "sonarr_analyzer.auth.connect",
            side_effect=sqlite3.OperationalError("disk I/O error: /app/data/users.db"),
        ):
            success, _, msg = self.manager.authenticate("target", "password123")
        self.assertFalse(success)
        self.assertEqual(msg, "Sign-in failed")

    def test_has_users_raises_instead_of_claiming_there_are_none(self):
        """False would show the first-account form to anyone while the database fails."""
        self.manager.create_user("target", "password123")
        with unittest.mock.patch(
            "sonarr_analyzer.auth.connect", side_effect=sqlite3.OperationalError("locked")
        ):
            with self.assertRaises(sqlite3.OperationalError):
                self.manager.has_users()

    def test_unknown_user_message_matches_wrong_password(self):
        self.manager.create_user("target", "password123")
        _, _, unknown = self.manager.authenticate("nobody", "password123")
        _, _, wrong = self.manager.authenticate("target", "wrong-password")
        self.assertEqual(unknown, wrong)

    # --- Password checks ---------------------------------------------------

    def test_verify_password_has_no_side_effects(self):
        self.manager.create_user("target", "password123")
        user = self.manager.get_user_by_username("target")

        self.assertTrue(self.manager.verify_password(user["id"], "password123"))
        self.assertFalse(self.manager.verify_password(user["id"], "nope"))
        self.assertIsNone(self.manager.get_user(user["id"])["last_login"])

    def test_password_over_72_bytes_rejected(self):
        success, msg = self.manager.create_user("longpw", "é" * 37)  # 74 bytes
        self.assertFalse(success)
        self.assertIn("72 bytes", msg)


class TestApiTokens(unittest.TestCase):
    """Device tokens for the mobile API (https://sonarr-analyzer.dev/docs/api/)."""

    def setUp(self):
        self.test_db = "test_tokens_temp.db"
        self.manager = UserManager(self.test_db)
        self.manager.create_user("alice", "password123")
        self.manager.create_user("bob", "password123")
        self.alice = self.manager.get_user_by_username("alice")["id"]
        self.bob = self.manager.get_user_by_username("bob")["id"]

    def tearDown(self):
        if os.path.exists(self.test_db):
            os.remove(self.test_db)

    def _rows(self, sql):
        conn = sqlite3.connect(self.test_db)
        rows = conn.execute(sql).fetchall()
        conn.close()
        return rows

    def test_token_identifies_its_user(self):
        token = self.manager.create_api_token(self.alice, "Alice's iPhone")

        self.assertTrue(token.startswith("sa_"))
        user = self.manager.user_for_token(token)
        self.assertEqual(user["id"], self.alice)
        self.assertEqual(user["username"], "alice")
        self.assertIn("token_id", user)

    def test_only_the_sha256_of_the_token_is_stored(self):
        token = self.manager.create_api_token(self.alice, "phone")

        (stored,) = self._rows("SELECT token_hash FROM api_tokens")
        self.assertEqual(stored[0], hashlib.sha256(token.encode()).hexdigest())
        everything = repr(self._rows("SELECT * FROM api_tokens"))
        self.assertNotIn(token, everything)

    def test_unknown_or_empty_token_is_rejected(self):
        self.manager.create_api_token(self.alice, "phone")
        self.assertIsNone(self.manager.user_for_token("sa_not-a-real-token"))
        self.assertIsNone(self.manager.user_for_token(""))
        self.assertIsNone(self.manager.user_for_token(None))

    def test_no_token_for_unknown_or_inactive_user(self):
        self.assertIsNone(self.manager.create_api_token(9999, "phone"))
        self.manager.set_active(self.bob, False)
        self.assertIsNone(self.manager.create_api_token(self.bob, "phone"))

    def test_device_name_is_trimmed_and_bounded(self):
        self.manager.create_api_token(self.alice, "  " + "x" * 300 + "  ")
        self.manager.create_api_token(self.alice, "   ")
        names = sorted(t["device_name"] for t in self.manager.list_api_tokens(self.alice))
        self.assertEqual(names, ["Unknown device", "x" * 100])

    def test_list_shows_only_own_tokens_without_secrets(self):
        self.manager.create_api_token(self.alice, "Alice phone")
        self.manager.create_api_token(self.bob, "Bob phone")

        tokens = self.manager.list_api_tokens(self.alice)
        self.assertEqual([t["device_name"] for t in tokens], ["Alice phone"])
        self.assertEqual(set(tokens[0]), {"id", "device_name", "created_at", "last_used_at"})

    def test_revoke_own_token(self):
        token = self.manager.create_api_token(self.alice, "phone")
        token_id = self.manager.user_for_token(token)["token_id"]

        self.assertTrue(self.manager.revoke_api_token(self.alice, token_id))
        self.assertIsNone(self.manager.user_for_token(token))
        self.assertEqual(self.manager.list_api_tokens(self.alice), [])

    def test_cannot_revoke_another_users_token(self):
        token = self.manager.create_api_token(self.alice, "phone")
        token_id = self.manager.user_for_token(token)["token_id"]

        self.assertFalse(self.manager.revoke_api_token(self.bob, token_id))
        self.assertIsNotNone(self.manager.user_for_token(token))

    def test_deactivated_user_tokens_stop_working(self):
        token = self.manager.create_api_token(self.bob, "phone")
        self.manager.set_active(self.bob, False)
        self.assertIsNone(self.manager.user_for_token(token))

    def test_password_change_revokes_all_tokens(self):
        first = self.manager.create_api_token(self.alice, "phone")
        second = self.manager.create_api_token(self.alice, "tablet")
        other = self.manager.create_api_token(self.bob, "phone")

        self.manager.update_password(self.alice, "newpassword456")

        self.assertIsNone(self.manager.user_for_token(first))
        self.assertIsNone(self.manager.user_for_token(second))
        self.assertIsNotNone(self.manager.user_for_token(other))

    def test_deleting_user_removes_tokens_and_pairing_codes(self):
        self.manager.create_api_token(self.bob, "phone")
        conn = sqlite3.connect(self.test_db)
        conn.execute(
            "INSERT INTO pairing_codes (code_hash, user_id, expires_at) VALUES ('h', ?, 'x')",
            (self.bob,),
        )
        conn.commit()
        conn.close()

        self.manager.delete_user(self.bob)

        self.assertEqual(self._rows("SELECT * FROM api_tokens"), [])
        self.assertEqual(self._rows("SELECT * FROM pairing_codes"), [])

    def _set_last_used(self, minutes_ago):
        when = (datetime.now() - timedelta(minutes=minutes_ago)).isoformat()
        conn = sqlite3.connect(self.test_db)
        conn.execute("UPDATE api_tokens SET last_used_at = ?", (when,))
        conn.commit()
        conn.close()
        return when

    def test_first_use_records_last_used(self):
        token = self.manager.create_api_token(self.alice, "phone")
        self.assertIsNone(self.manager.list_api_tokens(self.alice)[0]["last_used_at"])
        self.manager.user_for_token(token)
        self.assertIsNotNone(self.manager.list_api_tokens(self.alice)[0]["last_used_at"])

    def test_last_used_is_written_at_most_every_five_minutes(self):
        token = self.manager.create_api_token(self.alice, "phone")

        recent = self._set_last_used(minutes_ago=1)
        self.manager.user_for_token(token)
        self.assertEqual(self.manager.list_api_tokens(self.alice)[0]["last_used_at"], recent)

        old = self._set_last_used(minutes_ago=10)
        self.manager.user_for_token(token)
        self.assertGreater(self.manager.list_api_tokens(self.alice)[0]["last_used_at"], old)


class TestPairingCodes(unittest.TestCase):
    """One-time codes shown as a QR in My profile (https://sonarr-analyzer.dev/docs/api/)."""

    def setUp(self):
        self.test_db = "test_pairing_temp.db"
        self.manager = UserManager(self.test_db)
        self.manager.create_user("alice", "password123")
        self.manager.create_user("bob", "password123")
        self.alice = self.manager.get_user_by_username("alice")["id"]
        self.bob = self.manager.get_user_by_username("bob")["id"]

    def tearDown(self):
        if os.path.exists(self.test_db):
            os.remove(self.test_db)

    def _sql(self, sql, params=()):
        conn = sqlite3.connect(self.test_db)
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        conn.close()
        return rows

    def test_redeeming_a_code_signs_the_device_in(self):
        code = self.manager.create_pairing_code(self.alice)

        user, token = self.manager.redeem_pairing_code(code, "Alice's iPhone")

        self.assertEqual(user, {"id": self.alice, "username": "alice"})
        self.assertEqual(self.manager.user_for_token(token)["id"], self.alice)
        devices = self.manager.list_api_tokens(self.alice)
        self.assertEqual([d["device_name"] for d in devices], ["Alice's iPhone"])

    def test_a_code_works_only_once(self):
        code = self.manager.create_pairing_code(self.alice)
        self.assertIsNotNone(self.manager.redeem_pairing_code(code, "phone"))
        self.assertIsNone(self.manager.redeem_pairing_code(code, "phone"))
        self.assertEqual(len(self.manager.list_api_tokens(self.alice)), 1)

    def test_an_expired_code_is_rejected(self):
        code = self.manager.create_pairing_code(self.alice)
        past = (datetime.now() - timedelta(seconds=1)).isoformat()
        self._sql("UPDATE pairing_codes SET expires_at = ?", (past,))

        self.assertIsNone(self.manager.redeem_pairing_code(code, "phone"))

    def test_codes_last_five_minutes(self):
        before = datetime.now()
        self.manager.create_pairing_code(self.alice)
        ((expires,),) = self._sql("SELECT expires_at FROM pairing_codes")
        lifetime = datetime.fromisoformat(expires) - before
        self.assertTrue(
            timedelta(minutes=4, seconds=59) < lifetime <= timedelta(minutes=5, seconds=1)
        )

    def test_unknown_or_empty_code_is_rejected(self):
        self.manager.create_pairing_code(self.alice)
        self.assertIsNone(self.manager.redeem_pairing_code("not-a-code", "phone"))
        self.assertIsNone(self.manager.redeem_pairing_code("", "phone"))
        self.assertIsNone(self.manager.redeem_pairing_code(None, "phone"))

    def test_only_the_hash_of_the_code_is_stored(self):
        code = self.manager.create_pairing_code(self.alice)
        ((stored,),) = self._sql("SELECT code_hash FROM pairing_codes")
        self.assertEqual(stored, hashlib.sha256(code.encode()).hexdigest())
        self.assertNotIn(code, repr(self._sql("SELECT * FROM pairing_codes")))

    def test_no_code_for_inactive_users_and_their_codes_stop_working(self):
        self.assertIsNone(self.manager.create_pairing_code(9999))
        code = self.manager.create_pairing_code(self.bob)
        self.manager.set_active(self.bob, False)

        self.assertIsNone(self.manager.redeem_pairing_code(code, "phone"))
        self.assertIsNone(self.manager.create_pairing_code(self.bob))

    def test_simultaneous_redeems_of_one_code_issue_one_token(self):
        for _ in range(5):
            code = self.manager.create_pairing_code(self.alice)
            barrier = threading.Barrier(4)
            results = []

            def redeem(code, barrier, results):
                barrier.wait()
                results.append(UserManager(self.test_db).redeem_pairing_code(code, "phone"))

            threads = [
                threading.Thread(target=redeem, args=(code, barrier, results)) for _ in range(4)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sum(r is not None for r in results), 1)

        self.assertEqual(len(self.manager.list_api_tokens(self.alice)), 5)

    def test_creating_a_code_clears_finished_ones(self):
        used = self.manager.create_pairing_code(self.alice)
        self.manager.redeem_pairing_code(used, "phone")
        self.manager.create_pairing_code(self.alice)
        past = (datetime.now() - timedelta(minutes=1)).isoformat()
        self._sql("UPDATE pairing_codes SET expires_at = ? WHERE used_at IS NULL", (past,))

        self.manager.create_pairing_code(self.bob)

        self.assertEqual(len(self._sql("SELECT * FROM pairing_codes")), 1)


if __name__ == "__main__":
    unittest.main()
