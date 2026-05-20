"""
Security module for encrypting and managing per-user Sonarr credentials.
Supports multiple Sonarr instances per user using Fernet symmetric encryption.
"""

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken


class TokenManager:
    """Manages encrypted storage of per-user, per-instance Sonarr API tokens."""

    def __init__(self, db_path: str = "data/tokens.db", key_file: str = "data/.master.key"):
        self.db_path = Path(db_path)
        self.key_file = Path(key_file)
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.key_file.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError as e:
            raise PermissionError(
                "Cannot create data directory. "
                "Please ensure the data directory is writable by UID 1000 (appuser). "
                "For bind mounts, run: sudo chown -R 1000:1000 /path/to/data"
            ) from e
        self.master_key = self._get_or_create_master_key()
        self.fernet = Fernet(self.master_key)
        self._init_database()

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

    def _init_database(self):
        """Create or migrate the tokens table for multi-instance support."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                instance_name TEXT NOT NULL DEFAULT 'default',
                sonarr_url TEXT NOT NULL,
                encrypted_token TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, instance_name)
            )
        """)

        # Migrate old single-token schema (user_id was PRIMARY KEY, no instance_name)
        cols = {row[1] for row in cursor.execute("PRAGMA table_info(user_tokens)")}
        if "instance_name" not in cols:
            cursor.execute(
                "ALTER TABLE user_tokens ADD COLUMN instance_name TEXT NOT NULL DEFAULT 'default'"
            )

        conn.commit()
        conn.close()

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

            data = {"sonarr_url": sonarr_url, "api_token": api_token}
            encrypted = self.fernet.encrypt(json.dumps(data).encode()).decode("utf-8")

            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO user_tokens (user_id, instance_name, sonarr_url, encrypted_token, updated_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(user_id, instance_name) DO UPDATE SET
                    sonarr_url=excluded.sonarr_url,
                    encrypted_token=excluded.encrypted_token,
                    updated_at=excluded.updated_at
            """, (user_id, instance_name, sonarr_url, encrypted, datetime.now().isoformat()))
            conn.commit()
            conn.close()
            return True, f"Token saved for instance '{instance_name}'"
        except Exception as e:
            return False, f"Error saving token: {str(e)}"

    def load_token(
        self, user_id: int, instance_name: str = "default"
    ) -> Tuple[bool, Optional[Dict], str]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT sonarr_url, encrypted_token FROM user_tokens
                WHERE user_id=? AND instance_name=?
            """, (user_id, instance_name))
            row = cursor.fetchone()
            conn.close()

            if not row:
                return False, None, f"No token found for instance '{instance_name}'"

            _, encrypted_token = row
            try:
                decrypted = self.fernet.decrypt(encrypted_token.encode("utf-8"))
                data = json.loads(decrypted.decode())
                return True, data, "Token loaded successfully"
            except InvalidToken:
                return False, None, "Invalid encryption key"

        except Exception as e:
            return False, None, f"Error loading token: {str(e)}"

    def has_token(self, user_id: int, instance_name: str = "default") -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM user_tokens WHERE user_id=? AND instance_name=?",
                (user_id, instance_name),
            )
            count = cursor.fetchone()[0]
            conn.close()
            return count > 0
        except Exception:
            return False

    def has_any_token(self, user_id: int) -> bool:
        """Return True if the user has at least one saved instance."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM user_tokens WHERE user_id=?", (user_id,))
            count = cursor.fetchone()[0]
            conn.close()
            return count > 0
        except Exception:
            return False

    def list_instances(self, user_id: int) -> List[Dict]:
        """Return all saved instances for a user."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT instance_name, sonarr_url, updated_at
                FROM user_tokens WHERE user_id=?
                ORDER BY instance_name
            """, (user_id,))
            rows = cursor.fetchall()
            conn.close()
            return [
                {"instance_name": r[0], "sonarr_url": r[1], "updated_at": r[2]}
                for r in rows
            ]
        except Exception as e:
            print(f"Error listing instances: {e}")
            return []

    def delete_token(
        self, user_id: int, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM user_tokens WHERE user_id=? AND instance_name=?",
                (user_id, instance_name),
            )
            deleted = cursor.rowcount > 0
            conn.commit()
            conn.close()
            if deleted:
                return True, f"Instance '{instance_name}' deleted"
            return True, "No token found to delete"
        except Exception as e:
            return False, f"Error deleting token: {str(e)}"
