"""
SQLite helpers shared by all stores: connections, schema migrations and table rebuilds.
"""

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, List, Sequence, Union

logger = logging.getLogger(__name__)

Migration = Callable[[sqlite3.Connection], None]

BUSY_TIMEOUT_MS = 10_000


def ensure_parent_dir(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except PermissionError as e:
        raise PermissionError(
            f"Cannot create directory {path.parent}. "
            "Please ensure the data directory is writable by UID 1000 (appuser). "
            "For bind mounts, run: sudo chown -R 1000:1000 /path/to/data"
        ) from e


@contextmanager
def connect(db_path: Union[str, Path]) -> Iterator[sqlite3.Connection]:
    """
    Open a connection that commits on success, rolls back on error and always closes.
    """
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate(db_path: Union[str, Path], migrations: Sequence[Migration]) -> None:
    """
    Apply pending migrations in order, tracking progress in PRAGMA user_version.

    Each migration runs in its own transaction together with the version bump, so a
    failure leaves the database at the last fully applied version.
    """
    conn = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    try:
        # No WAL: /app/data is often a NAS bind mount, and WAL breaks on network filesystems.
        # busy_timeout is enough to serialise the scheduler thread with UI sessions.
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        while True:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version >= len(migrations):
                conn.execute("COMMIT")
                break
            try:
                migrations[version](conn)
                conn.execute(f"PRAGMA user_version={version + 1}")
                conn.execute("COMMIT")
                logger.info("Migrated %s to schema version %d", db_path, version + 1)
            except Exception:
                conn.execute("ROLLBACK")
                raise
    finally:
        conn.close()


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def has_unique_constraint(conn: sqlite3.Connection, table: str, columns: Sequence[str]) -> bool:
    """True if the table has a UNIQUE index over exactly these columns, in this order."""
    for idx in conn.execute(f"PRAGMA index_list({table})"):
        name, unique = idx[1], idx[2]
        if not unique:
            continue
        idx_cols = [r[2] for r in conn.execute(f"PRAGMA index_info({name})")]
        if idx_cols == list(columns):
            return True
    return False


def rebuild_table(conn: sqlite3.Connection, table: str, create_sql: str) -> None:
    """
    Recreate `table` with `create_sql`, copying every column both schemas share.

    `create_sql` must create a table named `table`. Columns that only exist in the new
    schema get their declared defaults. Indexes on the old table are dropped with it,
    so callers recreate them afterwards.
    """
    tmp = f"{table}__new"
    conn.execute(create_sql.replace(table, tmp, 1))
    old_cols = set(table_columns(conn, table))
    shared = [c for c in table_columns(conn, tmp) if c in old_cols]
    cols = ", ".join(shared)
    conn.execute(f"INSERT OR IGNORE INTO {tmp} ({cols}) SELECT {cols} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
