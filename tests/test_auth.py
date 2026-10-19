"""
Unit tests for authentication module.
Tests user creation, login, password hashing, activation and deletion.
"""

import os
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sonarr_analyzer.auth import MAX_FAILED_ATTEMPTS, UserManager  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
