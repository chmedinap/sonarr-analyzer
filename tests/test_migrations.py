"""
Upgrade tests: open databases created by v0.3 / v0.4 and check they migrate cleanly.
"""

import json
import sqlite3

import bcrypt
import pandas as pd
import pytest
from cryptography.fernet import Fernet

from sonarr_analyzer import auth, security, storage
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.db import migrate as db_migrate
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import HistoryDatabase

V03_TOKENS = """
    CREATE TABLE user_tokens (
        user_id INTEGER PRIMARY KEY,
        sonarr_url TEXT NOT NULL,
        encrypted_token TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
"""

V03_HISTORY = """
    CREATE TABLE history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        analysis_date TEXT NOT NULL,
        series_id INTEGER NOT NULL,
        series_title TEXT NOT NULL,
        year TEXT,
        status TEXT,
        episode_count INTEGER,
        total_size_gb REAL,
        avg_size_mb REAL,
        z_score REAL,
        is_outlier INTEGER,
        UNIQUE(user_id, analysis_date, series_id)
    )
"""

V03_SUMMARY = """
    CREATE TABLE analysis_summary (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        analysis_date TEXT NOT NULL,
        total_series INTEGER,
        total_episodes INTEGER,
        total_storage_gb REAL,
        mean_avg_size_mb REAL,
        std_avg_size_mb REAL,
        outlier_count INTEGER,
        outlier_percentage REAL,
        UNIQUE(user_id, analysis_date)
    )
"""

V04_USERS = """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin', 'readonly')),
        created_at TEXT NOT NULL,
        last_login TEXT,
        is_active INTEGER DEFAULT 1
    )
"""


def _exec(path, *statements, params=()):
    conn = sqlite3.connect(path)
    for sql in statements:
        conn.execute(sql, params) if params else conn.execute(sql)
    conn.commit()
    conn.close()


def _user_version(path):
    conn = sqlite3.connect(path)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    return version


def _sample_df():
    return pd.DataFrame(
        {
            "series_id": [1],
            "title": ["Series A"],
            "year": ["2020"],
            "status": ["continuing"],
            "episode_count": [10],
            "total_size_gb": [5.0],
            "avg_size_mb": [500.0],
            "z_score": [0.0],
            "is_outlier": [False],
        }
    )


STATS = {"mean": 500.0, "std": 0.0, "outlier_count": 0, "outlier_percentage": 0.0}


# ---------------------------------------------------------------------------
# tokens.db
# ---------------------------------------------------------------------------


@pytest.fixture
def legacy_tokens(tmp_path):
    """A v0.3 tokens.db holding one encrypted credential for user 1."""
    db, key_file = tmp_path / "tokens.db", tmp_path / ".master.key"
    key = Fernet.generate_key()
    key_file.write_bytes(key)
    payload = {"sonarr_url": "http://old:8989", "api_token": "oldkey"}
    encrypted = Fernet(key).encrypt(json.dumps(payload).encode()).decode()
    _exec(db, V03_TOKENS)
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO user_tokens VALUES (1, 'http://old:8989', ?, '2024-01-01')", (encrypted,)
    )
    conn.commit()
    conn.close()
    return db, key_file


def test_v03_tokens_keep_existing_credential(legacy_tokens):
    tm = TokenManager(*map(str, legacy_tokens))
    ok, data, _ = tm.load_token(1, "default")
    assert ok
    assert data == {"sonarr_url": "http://old:8989", "api_token": "oldkey"}


def test_v03_tokens_allow_multiple_instances(legacy_tokens):
    tm = TokenManager(*map(str, legacy_tokens))
    assert tm.save_token(1, "http://a:8989", "k1", "default")[0]
    assert tm.save_token(1, "http://b:8989", "k2", "4k")[0]
    assert [i["instance_name"] for i in tm.list_instances(1)] == ["4k", "default"]


def test_half_migrated_v04_tokens_are_repaired(legacy_tokens):
    """v0.4 added instance_name to the v0.3 table but kept user_id as PRIMARY KEY."""
    db, key_file = legacy_tokens
    _exec(db, "ALTER TABLE user_tokens ADD COLUMN instance_name TEXT NOT NULL DEFAULT 'default'")

    tm = TokenManager(str(db), str(key_file))
    assert tm.save_token(1, "http://b:8989", "k2", "4k")[0]
    assert tm.load_token(1, "default")[0]
    assert _user_version(db) == len(security.MIGRATIONS)


# ---------------------------------------------------------------------------
# sonarr_history.db
# ---------------------------------------------------------------------------


@pytest.fixture
def legacy_history(tmp_path):
    db = tmp_path / "sonarr_history.db"
    _exec(db, V03_HISTORY, V03_SUMMARY)
    _exec(
        db,
        "INSERT INTO history (user_id, analysis_date, series_id, series_title, episode_count,"
        " total_size_gb, avg_size_mb, z_score, is_outlier)"
        " VALUES (1, '2024-01-01 10:00:00', 1, 'Old Show', 3, 1.5, 512, 0, 0)",
        "INSERT INTO analysis_summary (user_id, analysis_date, total_series, total_episodes,"
        " total_storage_gb) VALUES (1, '2024-01-01 10:00:00', 1, 3, 1.5)",
    )
    return db


def test_v03_history_rows_are_preserved(legacy_history):
    hdb = HistoryDatabase(str(legacy_history))
    df = hdb.load_analysis(1, "2024-01-01 10:00:00", "default")
    assert df is not None
    assert df.iloc[0]["series_title"] == "Old Show"
    assert df.iloc[0]["primary_quality"] == "Unknown"
    assert hdb.get_summary(1, "2024-01-01 10:00:00", "default")["total_series"] == 1


def test_two_instances_can_save_at_the_same_time(legacy_history):
    hdb = HistoryDatabase(str(legacy_history))
    date = "2024-02-01 10:00:00"
    assert hdb.save_analysis(1, _sample_df(), STATS, date, instance_name="default")[0]
    assert hdb.save_analysis(1, _sample_df(), STATS, date, instance_name="4k")[0]
    assert hdb.get_analysis_dates(1, "4k") == [date]


def test_v03_history_gains_media_columns(legacy_history):
    hdb = HistoryDatabase(str(legacy_history))
    conn = sqlite3.connect(legacy_history)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(history)")}
    summary_cols = {r[1] for r in conn.execute("PRAGMA table_info(analysis_summary)")}
    conn.close()
    assert {"mb_per_min", "total_minutes", "primary_codec"} <= cols
    assert {"mode", "outlier_metric", "disk_total_gb", "disk_free_gb"} <= summary_cols
    # Old analyses were full analyses
    assert hdb.get_summary(1, "2024-01-01 10:00:00", "default")["mode"] == "full"


def test_history_migrations_are_idempotent(legacy_history):
    HistoryDatabase(str(legacy_history))
    HistoryDatabase(str(legacy_history))
    assert _user_version(legacy_history) == len(storage.MIGRATIONS)


# ---------------------------------------------------------------------------
# users.db
# ---------------------------------------------------------------------------


def test_v04_roles_are_dropped_and_readonly_users_disabled(tmp_path):
    db = tmp_path / "users.db"
    _exec(db, V04_USERS)
    hashed = bcrypt.hashpw(b"password123", bcrypt.gensalt(rounds=4)).decode()
    for name, role in (("boss", "admin"), ("viewer", "readonly")):
        _exec(
            db,
            "INSERT INTO users (username, password_hash, role, created_at) "
            "VALUES (?, ?, ?, '2024-01-01')",
            params=(name, hashed, role),
        )

    um = UserManager(str(db))

    assert um.authenticate("boss", "password123")[0]
    assert um.get_user_by_username("boss")["is_active"]
    assert not um.get_user_by_username("viewer")["is_active"]
    conn = sqlite3.connect(db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(users)")]
    conn.close()
    assert "role" not in cols
    assert _user_version(db) == len(auth.MIGRATIONS)


def _v06_users_db(path):
    """users.db as v0.6 leaves it: the first three migrations and one user."""
    db_migrate(path, auth.MIGRATIONS[:3])
    hashed = bcrypt.hashpw(b"password123", bcrypt.gensalt(rounds=4)).decode()
    _exec(
        path,
        "INSERT INTO users (username, password_hash, created_at) VALUES ('carol', ?, '2026-01-01')",
        params=(hashed,),
    )


def _tables(path):
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    return names


def test_v06_users_gain_token_tables_and_still_log_in(tmp_path):
    db = tmp_path / "users.db"
    _v06_users_db(db)

    um = UserManager(str(db))

    assert um.authenticate("carol", "password123")[0]
    assert {"api_tokens", "pairing_codes"} <= _tables(db)
    assert _user_version(db) == len(auth.MIGRATIONS)


def test_v06_code_still_opens_a_v07_users_db(tmp_path):
    """Rolling back to v0.6: its three migrations see a newer schema and change nothing."""
    db = tmp_path / "users.db"
    _v06_users_db(db)
    um = UserManager(str(db))
    um.create_api_token(um.get_user_by_username("carol")["id"], "phone")

    db_migrate(db, auth.MIGRATIONS[:3])

    assert _user_version(db) == len(auth.MIGRATIONS)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT username FROM users").fetchall() == [("carol",)]
    conn.close()
