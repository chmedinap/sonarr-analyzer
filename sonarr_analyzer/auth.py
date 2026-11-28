"""
Authentication module for user management with secure password hashing.
Every user has full access to their own Sonarr instances and history.
"""

import hashlib
import logging
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import bcrypt

from sonarr_analyzer.db import connect, ensure_parent_dir, migrate, rebuild_table, table_columns

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 8
# Usernames are shown to every user as Markdown: no symbols that could make links or images
USERNAME_RE = re.compile(r"[\w.@-]{3,64}")
# bcrypt only uses the first 72 bytes of a password (and bcrypt >= 5 rejects longer ones)
MAX_PASSWORD_BYTES = 72
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5
# Mobile API device tokens: "sa_" + random, only their sha256 is stored
TOKEN_PREFIX = "sa_"
MAX_DEVICE_NAME = 100
# last_used_at is rewritten at most this often, so authenticated requests rarely write
LAST_USED_RESOLUTION = timedelta(minutes=5)
# One-time codes shown as a QR in My profile
PAIRING_CODE_LIFETIME = timedelta(minutes=5)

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


def _migration_4_api_tokens(conn: sqlite3.Connection) -> None:
    """Device tokens and one-time pairing codes for the mobile API (v0.7)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            device_name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            last_used_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pairing_codes (
            code_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT
        )
        """
    )


MIGRATIONS = [
    _migration_1_baseline,
    _migration_2_drop_roles,
    _migration_3_login_lockout,
    _migration_4_api_tokens,
]


def _locked_message(until: datetime, now: datetime) -> str:
    minutes = int((until - now).total_seconds()) // 60
    return f"Too many failed attempts. Try again in {minutes + 1} minute(s)"


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _insert_token(conn: sqlite3.Connection, user_id: int, device_name: str) -> str:
    """Store a new device token for `user_id` in the caller's transaction; returns it."""
    name = (device_name or "").strip()[:MAX_DEVICE_NAME] or "Unknown device"
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    conn.execute(
        """
        INSERT INTO api_tokens (user_id, device_name, token_hash, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (user_id, name, _sha256(token), datetime.now().isoformat()),
    )
    logger.info("Device token created for user %s (%s)", user_id, name)
    return token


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
            # Raise, never False: False shows the first-account form to anyone
            logger.exception("Error counting users")
            raise

    def create_user(self, username: str, password: str) -> Tuple[bool, str]:
        try:
            if not username or not password:
                return False, "Username and password cannot be empty"
            if len(username) < 3:
                return False, "Username must be at least 3 characters"
            if not USERNAME_RE.fullmatch(username):
                return (
                    False,
                    "Usernames may only contain letters, numbers, '.', '_', '-' and '@' "
                    "(at most 64 characters)",
                )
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
                    "SELECT id, username, password_hash, is_active FROM users WHERE username = ?",
                    (username,),
                ).fetchone()
            if not row:
                self._verify_password(password, self._dummy_hash)
                return False, None, "Invalid username or password"

            user_id, username, password_hash, is_active = row
            # One atomic step before the slow bcrypt check: count this attempt (starting over
            # if a lock has expired) and read the lock. Parallel guesses each get their own
            # number, so at most MAX_FAILED_ATTEMPTS passwords are ever checked per lock.
            with connect(self.db_path) as conn:
                attempt, locked_until = conn.execute(
                    """
                    UPDATE users SET
                        failed_attempts = CASE WHEN locked_until <= :now THEN 1
                                               ELSE failed_attempts + 1 END,
                        locked_until = CASE WHEN locked_until <= :now THEN NULL
                                            ELSE locked_until END
                    WHERE id = :id
                    RETURNING failed_attempts, locked_until
                    """,
                    {"now": now.isoformat(), "id": user_id},
                ).fetchone()
            if locked_until:
                return False, None, _locked_message(datetime.fromisoformat(locked_until), now)
            if attempt > MAX_FAILED_ATTEMPTS:
                return False, None, _locked_message(self._lock(user_id, username, now), now)

            if not self._verify_password(password, password_hash):
                if attempt == MAX_FAILED_ATTEMPTS:
                    self._lock(user_id, username, now)
                return False, None, "Invalid username or password"

            with connect(self.db_path) as conn:
                if not is_active:
                    # Only after the password: otherwise this reveals a disabled account
                    conn.execute("UPDATE users SET failed_attempts = 0 WHERE id = ?", (user_id,))
                    return False, None, "User account is disabled"
                conn.execute(
                    """
                    UPDATE users SET last_login = ?, failed_attempts = 0, locked_until = NULL
                    WHERE id = ?
                    """,
                    (now.isoformat(), user_id),
                )
            return True, {"id": user_id, "username": username}, "Authentication successful"
        except Exception:
            # The exception text (paths, SQLite errors) is for the log, not for the sign-in form
            logger.exception("Authentication error")
            return False, None, "Sign-in failed"

    def _lock(self, user_id: int, username: str, now: datetime) -> datetime:
        """Lock the account. The counter is kept, so guesses already in flight stay locked out;
        it starts over when the lock expires (see authenticate)."""
        until = now + timedelta(minutes=LOCKOUT_MINUTES)
        with connect(self.db_path) as conn:
            conn.execute(
                "UPDATE users SET locked_until = COALESCE(locked_until, ?) WHERE id = ?",
                (until.isoformat(), user_id),
            )
        logger.warning("Locking account %r after repeated failures", username)
        return until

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
                revoked = conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))
            if revoked.rowcount:
                logger.info(
                    "Password change revoked %d device token(s) of user %s",
                    revoked.rowcount,
                    user_id,
                )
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
                conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM pairing_codes WHERE user_id = ?", (user_id,))
            return True, "User deleted successfully"
        except Exception as e:
            logger.exception("Error deleting user")
            return False, f"Error deleting user: {str(e)}"

    # --- Mobile API device tokens ----------------------------------------------------

    def create_api_token(self, user_id: int, device_name: str) -> Optional[str]:
        """
        Issue a token for one device of an active user. The value is returned once and
        only its sha256 is stored. None if the user does not exist or is inactive.
        """
        try:
            with connect(self.db_path) as conn:
                if not self._is_active(conn, user_id):
                    return None
                return _insert_token(conn, user_id, device_name)
        except Exception:
            logger.exception("Error creating device token")
            return None

    @staticmethod
    def _is_active(conn: sqlite3.Connection, user_id: int) -> bool:
        row = conn.execute("SELECT is_active FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and row[0])

    def create_pairing_code(self, user_id: int) -> Optional[str]:
        """
        A one-time code for adding a device by QR, valid PAIRING_CODE_LIFETIME. Only its
        sha256 is stored. None for unknown or inactive users. Clears finished codes.
        """
        code = secrets.token_urlsafe(24)
        now = datetime.now()
        try:
            with connect(self.db_path) as conn:
                if not self._is_active(conn, user_id):
                    return None
                conn.execute(
                    "DELETE FROM pairing_codes WHERE used_at IS NOT NULL OR expires_at <= ?",
                    (now.isoformat(),),
                )
                conn.execute(
                    "INSERT INTO pairing_codes (code_hash, user_id, expires_at) VALUES (?, ?, ?)",
                    (_sha256(code), user_id, (now + PAIRING_CODE_LIFETIME).isoformat()),
                )
            logger.info("Pairing code created for user %s", user_id)
            return code
        except Exception:
            logger.exception("Error creating pairing code")
            return None

    def redeem_pairing_code(
        self, code: Optional[str], device_name: str
    ) -> Optional[Tuple[Dict, str]]:
        """
        Use a pairing code: returns ({id, username}, device token), or None if the code is
        unknown, used, expired or its user is inactive. Marking it used and issuing the
        token happen in one transaction, so a code can never be redeemed twice.
        """
        if not code:
            return None
        now = datetime.now().isoformat()
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT u.id, u.username FROM pairing_codes p JOIN users u ON u.id = p.user_id
                    WHERE p.code_hash = ? AND p.used_at IS NULL AND p.expires_at > ?
                      AND u.is_active = 1
                    """,
                    (_sha256(code), now),
                ).fetchone()
                if not row:
                    return None
                claimed = conn.execute(
                    "UPDATE pairing_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL",
                    (now, _sha256(code)),
                )
                if claimed.rowcount != 1:
                    return None
                token = _insert_token(conn, row[0], device_name)
            return {"id": row[0], "username": row[1]}, token
        except Exception:
            logger.exception("Error redeeming pairing code")
            return None

    def user_for_token(self, token: Optional[str]) -> Optional[Dict]:
        """
        The active user a token belongs to, as {id, username, token_id}, or None.
        Records the time of use, at most once per LAST_USED_RESOLUTION. Database errors
        propagate (the API answers 500, which the apps treat as "server unavailable").
        """
        if not token:
            return None
        try:
            now = datetime.now()
            with connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT t.id, t.last_used_at, u.id, u.username
                    FROM api_tokens t JOIN users u ON u.id = t.user_id
                    WHERE t.token_hash = ? AND u.is_active = 1
                    """,
                    (_sha256(token),),
                ).fetchone()
                if not row:
                    return None
                token_id, last_used, user_id, username = row
                if not last_used or now - datetime.fromisoformat(last_used) >= LAST_USED_RESOLUTION:
                    conn.execute(
                        "UPDATE api_tokens SET last_used_at = ? WHERE id = ?",
                        (now.isoformat(), token_id),
                    )
            return {"id": user_id, "username": username, "token_id": token_id}
        except Exception:
            # Raise, never None: the API would answer 401 and the apps would forget the device
            logger.exception("Error checking device token")
            raise

    def list_api_tokens(self, user_id: int) -> List[Dict]:
        """A user's devices, newest first (no token data)."""
        try:
            with connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT id, device_name, created_at, last_used_at FROM api_tokens
                    WHERE user_id = ? ORDER BY created_at DESC, id DESC
                    """,
                    (user_id,),
                ).fetchall()
            keys = ("id", "device_name", "created_at", "last_used_at")
            return [dict(zip(keys, r)) for r in rows]
        except Exception:
            logger.exception("Error listing device tokens")
            return []

    def revoke_api_token(self, user_id: int, token_id: int) -> bool:
        """Delete one of the user's own tokens. False if it is not theirs or already gone."""
        try:
            with connect(self.db_path) as conn:
                cursor = conn.execute(
                    "DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id)
                )
            if cursor.rowcount:
                logger.info("Device token %s of user %s revoked", token_id, user_id)
            return cursor.rowcount > 0
        except Exception:
            logger.exception("Error revoking device token")
            return False
