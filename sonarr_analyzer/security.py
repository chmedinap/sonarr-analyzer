"""
Security module for encrypting and managing per-user Sonarr credentials.
Supports multiple Sonarr instances per user using Fernet symmetric encryption.
"""

import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken

from sonarr_analyzer.db import (
    connect,
    ensure_parent_dir,
    has_unique_constraint,
    migrate,
    rebuild_table,
    table_exists,
)
from sonarr_analyzer.sonarr_client import validate_url

logger = logging.getLogger(__name__)

INSTANCE_NAME_RE = re.compile(r"[A-Za-z0-9 _-]{1,32}")

TOKENS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS user_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        instance_name TEXT NOT NULL DEFAULT 'default',
        sonarr_url TEXT NOT NULL,
        encrypted_token TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(user_id, instance_name)
    )
"""


def _migration_1_multi_instance(conn: sqlite3.Connection) -> None:
    """
    Bring any legacy schema to the multi-instance layout.

    v0.3 used user_id as PRIMARY KEY (one instance per user). v0.4 only added an
    instance_name column on upgrade, keeping that primary key, so saving failed with
    "ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE constraint".
    """
    if not table_exists(conn, "user_tokens"):
        conn.execute(TOKENS_SCHEMA)
    elif not has_unique_constraint(conn, "user_tokens", ["user_id", "instance_name"]):
        rebuild_table(conn, "user_tokens", TOKENS_SCHEMA)


def _migration_2_connection_status(conn: sqlite3.Connection) -> None:
    """Result of the last connection test, shown on the Instances page (v0.6)."""
    conn.execute("ALTER TABLE user_tokens ADD COLUMN last_status TEXT")
    conn.execute("ALTER TABLE user_tokens ADD COLUMN last_status_message TEXT")
    conn.execute("ALTER TABLE user_tokens ADD COLUMN last_checked_at TEXT")


MIGRATIONS = [_migration_1_multi_instance, _migration_2_connection_status]


class TokenManager:
    """Manages encrypted storage of per-user, per-instance Sonarr API tokens."""

    def __init__(self, db_path: str = "data/tokens.db", key_file: str = "data/.master.key"):
        self.db_path = Path(db_path)
        self.key_file = Path(key_file)
        ensure_parent_dir(self.db_path)
        ensure_parent_dir(self.key_file)
        self.master_key = self._get_or_create_master_key()
        self.fernet = Fernet(self.master_key)
        migrate(self.db_path, MIGRATIONS)

    def _get_or_create_master_key(self) -> bytes:
        if self.key_file.exists():
            with open(self.key_file, "rb") as f:
                return f.read()
        key = Fernet.generate_key()
        with open(self.key_file, "wb") as f:
            f.write(key)
        try:
            os.chmod(self.key_file, 0o600)
        except OSError:
            pass
        return key

    # -------------------------------------------------------------------------
    # Token operations
    # -------------------------------------------------------------------------

    def save_token(
        self,
        user_id: int,
        sonarr_url: str,
        api_token: str,
        instance_name: str = "default",
    ) -> Tuple[bool, str]:
        try:
            if not sonarr_url or not api_token:
                return False, "URL and API token cannot be empty"
            if not instance_name.strip():
                return False, "Instance name cannot be empty"
            if not INSTANCE_NAME_RE.fullmatch(instance_name):
                return (
                    False,
                    "Instance name may only contain letters, numbers, spaces, '-' and '_' "
                    "(max 32 characters)",
                )
            valid, sonarr_url, error, _ = validate_url(sonarr_url)
            if not valid:
                return False, f"Invalid URL: {error}"

            data = {"sonarr_url": sonarr_url, "api_token": api_token}
            encrypted = self.fernet.encrypt(json.dumps(data).encode()).decode("utf-8")

            with connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO user_tokens
                        (user_id, instance_name, sonarr_url, encrypted_token, updated_at)
                    VALUES (?,?,?,?,?)
                    ON CONFLICT(user_id, instance_name) DO UPDATE SET
                        sonarr_url=excluded.sonarr_url,
                        encrypted_token=excluded.encrypted_token,
                        updated_at=excluded.updated_at
                    """,
                    (user_id, instance_name, sonarr_url, encrypted, datetime.now().isoformat()),
                )
            return True, f"Token saved for instance '{instance_name}'"
        except Exception as e:
            logger.exception("Error saving token")
            return False, f"Error saving token: {str(e)}"

    def load_token(
        self, user_id: int, instance_name: str = "default"
    ) -> Tuple[bool, Optional[Dict], str]:
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT encrypted_token FROM user_tokens
                    WHERE user_id=? AND instance_name=?
                    """,
                    (user_id, instance_name),
                ).fetchone()

            if not row:
                return False, None, f"No token found for instance '{instance_name}'"

            try:
                decrypted = self.fernet.decrypt(row[0].encode("utf-8"))
                data = json.loads(decrypted.decode())
                return True, data, "Token loaded successfully"
            except InvalidToken:
                return False, None, "Invalid encryption key"

        except Exception as e:
            logger.exception("Error loading token")
            return False, None, f"Error loading token: {str(e)}"

    def has_token(self, user_id: int, instance_name: str = "default") -> bool:
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM user_tokens WHERE user_id=? AND instance_name=?",
                    (user_id, instance_name),
                ).fetchone()
            return row[0] > 0
        except Exception:
            logger.exception("Error checking token")
            return False

    def has_any_token(self, user_id: int) -> bool:
        """Return True if the user has at least one saved instance."""
        try:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM user_tokens WHERE user_id=?", (user_id,)
                ).fetchone()
            return row[0] > 0
        except Exception:
            logger.exception("Error checking tokens")
            return False

    def list_instances(self, user_id: int) -> List[Dict]:
        """Return all saved instances for a user."""
        try:
            with connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT instance_name, sonarr_url, updated_at,
                           last_status, last_status_message, last_checked_at
                    FROM user_tokens WHERE user_id=?
                    ORDER BY instance_name
                    """,
                    (user_id,),
                ).fetchall()
            keys = (
                "instance_name",
                "sonarr_url",
                "updated_at",
                "last_status",
                "last_status_message",
                "last_checked_at",
            )
            return [dict(zip(keys, r)) for r in rows]
        except Exception:
            logger.exception("Error listing instances")
            return []

    def delete_token(self, user_id: int, instance_name: str = "default") -> Tuple[bool, str]:
        try:
            with connect(self.db_path) as conn:
                cursor = conn.execute(
                    "DELETE FROM user_tokens WHERE user_id=? AND instance_name=?",
                    (user_id, instance_name),
                )
                deleted = cursor.rowcount > 0
            if deleted:
                return True, f"Instance '{instance_name}' deleted"
            return True, "No token found to delete"
        except Exception as e:
            logger.exception("Error deleting token")
            return False, f"Error deleting token: {str(e)}"

    def delete_user_tokens(self, user_id: int) -> int:
        """Delete every saved instance of a user. Returns how many were removed."""
        try:
            with connect(self.db_path) as conn:
                return conn.execute("DELETE FROM user_tokens WHERE user_id=?", (user_id,)).rowcount
        except Exception:
            logger.exception("Error deleting user tokens")
            return 0

    def record_status(self, user_id: int, instance_name: str, ok: bool, message: str) -> None:
        """Remember the outcome of the last connection test for an instance."""
        try:
            with connect(self.db_path) as conn:
                conn.execute(
                    """
                    UPDATE user_tokens
                    SET last_status=?, last_status_message=?, last_checked_at=?
                    WHERE user_id=? AND instance_name=?
                    """,
                    (
                        "connected" if ok else "unreachable",
                        message,
                        datetime.now().isoformat(),
                        user_id,
                        instance_name,
                    ),
                )
        except Exception:
            logger.exception("Error recording instance status")
