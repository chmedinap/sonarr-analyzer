"""
Authentication module for user management with secure password hashing.
Every user has full access to their own Sonarr instances and history.
"""

import logging
import sqlite3
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import bcrypt

from sonarr_analyzer.db import connect, ensure_parent_dir, migrate, rebuild_table, table_columns

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 8
# bcrypt only uses the first 72 bytes of a password (and bcrypt >= 5 rejects longer ones)
MAX_PASSWORD_BYTES = 72
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5

# Schema as of migration 2. Later columns are added by their own migrations, so this
# must not change: migration 2 rebuilds legacy tables with it.
USERS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_login TEXT,
        is_active INTEGER NOT NULL DEFAULT 1
    )
"""

_USER_COLUMNS = "id, username, created_at, last_login, is_active, locked_until"


def _migration_1_baseline(conn: sqlite3.Connection) -> None:
    conn.execute(USERS_SCHEMA)


def _migration_2_drop_roles(conn: sqlite3.Connection) -> None:
    """
    Remove the admin/readonly role split (v0.5).

    Former read-only users are deactivated rather than silently granted full access;
    an existing user can reactivate them from User Management.
    """
    if "role" not in table_columns(conn, "users"):
        return
    conn.execute("UPDATE users SET is_active=0 WHERE role='readonly'")
    rebuild_table(conn, "users", USERS_SCHEMA)
    conn.execute("DROP INDEX IF EXISTS idx_username")


def _migration_3_login_lockout(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0")
    conn.execute("ALTER TABLE users ADD COLUMN locked_until TEXT")


MIGRATIONS = [_migration_1_baseline, _migration_2_drop_roles, _migration_3_login_lockout]


def _row_to_user(row) -> Dict:
    return {
        "id": row[0],
        "username": row[1],
        "created_at": row[2],
        "last_login": row[3],
        "is_active": row[4] == 1,
        "locked_until": row[5],
    }


def _validate_password(password: str) -> Optional[str]:
    """Return an error message, or None if the password is acceptable."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return f"Password must be at most {MAX_PASSWORD_BYTES} bytes"
    return None


class UserManager:
    """Manages user accounts and authentication with SQLite database."""

    def __init__(self, db_path: str = "data/users.db"):
        self.db_path = Path(db_path)
        ensure_parent_dir(self.db_path)
        migrate(self.db_path, MIGRATIONS)

    @cached_property
    def _dummy_hash(self) -> str:
        """Checked against unknown usernames so they take as long as wrong passwords."""
        return self._hash_password("not-a-real-password")

    def _hash_password(self, password: str) -> str:
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")

    def _verify_password(self, password: str, password_hash: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        except Exception:
            return False

    def has_users(self) -> bool:
        """Return True if at least one user exists."""
        try:
            with connect(self.db_path) as conn:
                return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
        except Exception:
            logger.exception("Error counting users")
            return False

    def create_user(self, username: str, password: str) -> Tuple[bool, str]:
        try:
            if not username or not password:
                return False, "Username and password cannot be empty"
            if len(username) < 3:
                return False, "Username must be at least 3 characters"
            error = _validate_password(password)
            if error:
                return False, error

            with connect(self.db_path) as conn:
                if conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone():
                    return False, "Username already exists"
                conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, self._hash_password(password), datetime.now().isoformat()),
                )
            return True, f"User '{username}' created successfully"
        except Exception as e:
            logger.exception("Error creating user")
            return False, f"Error creating user: {str(e)}"

    def authenticate(self, username: str, password: str) -> Tuple[bool, Optional[Dict], str]:
        """
        Log a user in. After MAX_FAILED_ATTEMPTS wrong passwords in a row the account is
        locked for LOCKOUT_MINUTES; a successful login resets the counter.
        """
        try:
            now = datetime.now()
            with connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT id, username, password_hash, is_active, failed_attempts, locked_until
                    FROM users WHERE username = ?
                    """,
                    (username,),
                ).fetchone()

                if not row:
                    self._verify_password(password, self._dummy_hash)
                    return False, None, "Invalid username or password"

                user_id, username, password_hash, is_active, failed, locked_until = row
                if locked_until and datetime.fromisoformat(locked_until) > now:
                    minutes = (
                        int((datetime.fromisoformat(locked_until) - now).total_seconds()) // 60
                    )
                    return (
                        False,
                        None,
                        f"Too many failed attempts. Try again in {minutes + 1} minute(s)",
                    )
                if not is_active:
                    return False, None, "User account is disabled"

                if not self._verify_password(password, password_hash):
                    failed += 1
                    lock = None
                    if failed >= MAX_FAILED_ATTEMPTS:
                        lock = (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                        failed = 0
                        logger.warning("Locking account %r after repeated failures", username)
                    conn.execute(
                        "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                        (failed, lock, user_id),
                    )
                    return False, None, "Invalid username or password"

                conn.execute(
                    """
                    UPDATE users SET last_login = ?, failed_attempts = 0, locked_until = NULL
                    WHERE id = ?
                    """,
                    (now.isoformat(), user_id),
                )

            return True, {"id": user_id, "username": username}, "Authentication successful"
        except Exception as e:
            logger.exception("Authentication error")
            return False, None, f"Authentication error: {str(e)}"

    def verify_password(self, user_id: int, password: str) -> bool:
        """Check a user's password without logging in (no last_login or lockout update)."""
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT password_hash FROM users WHERE id = ?", (user_id,)
                ).fetchone()
            return row is not None and self._verify_password(password, row[0])
        except Exception:
            logger.exception("Error verifying password")
            return False

    def get_user(self, user_id: int) -> Optional[Dict]:
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)
                ).fetchone()
            return _row_to_user(row) if row else None
        except Exception:
            logger.exception("Error getting user")
            return None

    def get_user_by_username(self, username: str) -> Optional[Dict]:
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    f"SELECT {_USER_COLUMNS} FROM users WHERE username = ?", (username,)
                ).fetchone()
            return _row_to_user(row) if row else None
        except Exception:
            logger.exception("Error getting user")
            return None

    def list_users(self) -> List[Dict]:
        try:
            with connect(self.db_path) as conn:
                rows = conn.execute(
                    f"SELECT {_USER_COLUMNS} FROM users ORDER BY created_at DESC"
                ).fetchall()
            return [_row_to_user(r) for r in rows]
        except Exception:
            logger.exception("Error listing users")
            return []

    def update_password(self, user_id: int, new_password: str) -> Tuple[bool, str]:
        """Set a new password. Also clears any login lockout on the account."""
        try:
            error = _validate_password(new_password)
            if error:
                return False, error
            with connect(self.db_path) as conn:
                cursor = conn.execute(
                    """
                    UPDATE users SET password_hash = ?, failed_attempts = 0, locked_until = NULL
                    WHERE id = ?
                    """,
                    (self._hash_password(new_password), user_id),
                )
                if cursor.rowcount == 0:
                    return False, "User not found"
            return True, "Password updated successfully"
        except Exception as e:
            logger.exception("Error updating password")
            return False, f"Error updating password: {str(e)}"

    def _is_last_active_user(self, conn: sqlite3.Connection, user_id: int) -> bool:
        others = conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_active = 1 AND id != ?", (user_id,)
        ).fetchone()[0]
        return others == 0

    def set_active(self, user_id: int, active: bool) -> Tuple[bool, str]:
        try:
            with connect(self.db_path) as conn:
                if not active and self._is_last_active_user(conn, user_id):
                    return False, "Cannot deactivate the last active user"
                cursor = conn.execute(
                    "UPDATE users SET is_active = ? WHERE id = ?", (1 if active else 0, user_id)
                )
                if cursor.rowcount == 0:
                    return False, "User not found"
            return True, "User activated" if active else "User deactivated"
        except Exception as e:
            logger.exception("Error updating user")
            return False, f"Error updating user: {str(e)}"

    def delete_user(self, user_id: int) -> Tuple[bool, str]:
        try:
            with connect(self.db_path) as conn:
                if self._is_last_active_user(conn, user_id):
                    return False, "Cannot delete the last active user"
                cursor = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
                if cursor.rowcount == 0:
                    return False, "User not found"
            return True, "User deleted successfully"
        except Exception as e:
            logger.exception("Error deleting user")
            return False, f"Error deleting user: {str(e)}"
