"""
Storage module for managing historical analysis data in SQLite.
Provides functions to save, load, and compare analysis results over time,
and to persist analysis schedules.
"""

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

from sonarr_analyzer.db import (
    connect,
    ensure_parent_dir,
    has_unique_constraint,
    migrate,
    rebuild_table,
    table_columns,
    table_exists,
)

logger = logging.getLogger(__name__)

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

HISTORY_SCHEMA = """
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        instance_name TEXT NOT NULL DEFAULT 'default',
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
        primary_quality TEXT DEFAULT 'Unknown',
        UNIQUE(user_id, instance_name, analysis_date, series_id)
    )
"""
HISTORY_UNIQUE = ["user_id", "instance_name", "analysis_date", "series_id"]

SUMMARY_SCHEMA = """
    CREATE TABLE IF NOT EXISTS analysis_summary (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        instance_name TEXT NOT NULL DEFAULT 'default',
        analysis_date TEXT NOT NULL,
        total_series INTEGER,
        total_episodes INTEGER,
        total_storage_gb REAL,
        mean_avg_size_mb REAL,
        std_avg_size_mb REAL,
        outlier_count INTEGER,
        outlier_percentage REAL,
        UNIQUE(user_id, instance_name, analysis_date)
    )
"""
SUMMARY_UNIQUE = ["user_id", "instance_name", "analysis_date"]

SCHEDULES_SCHEMA = """
    CREATE TABLE IF NOT EXISTS schedules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        instance_name TEXT NOT NULL DEFAULT 'default',
        frequency_hours INTEGER NOT NULL DEFAULT 24,
        last_run TEXT,
        next_run TEXT,
        enabled INTEGER DEFAULT 1,
        UNIQUE(user_id, instance_name)
    )
"""


def _ensure_table(conn: sqlite3.Connection, table: str, schema: str, unique: List[str]) -> None:
    """Create the table, or rebuild a legacy one that lacks columns or the unique key."""
    if not table_exists(conn, table):
        conn.execute(schema)
        return
    missing_cols = not {"instance_name", *unique} <= set(table_columns(conn, table))
    if missing_cols or not has_unique_constraint(conn, table, unique):
        rebuild_table(conn, table, schema)


def _migration_1_multi_instance(conn: sqlite3.Connection) -> None:
    """
    Bring v0.3/v0.4 schemas to the multi-instance layout.

    v0.3 keyed history by (user_id, analysis_date, series_id); v0.4 added the
    instance_name column on upgrade but kept that key, so two instances saved in the
    same second collided.
    """
    _ensure_table(conn, "history", HISTORY_SCHEMA, HISTORY_UNIQUE)
    _ensure_table(conn, "analysis_summary", SUMMARY_SCHEMA, SUMMARY_UNIQUE)
    conn.execute(SCHEDULES_SCHEMA)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_history_date ON history(analysis_date)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_history_series ON history(series_id, analysis_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_history_instance ON history(user_id, instance_name)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_summary_instance "
        "ON analysis_summary(user_id, instance_name)"
    )


def _migration_2_schedule_status(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE schedules ADD COLUMN last_status TEXT")
    conn.execute("ALTER TABLE schedules ADD COLUMN last_error TEXT")


def _migration_3_media_metrics(conn: sqlite3.Connection) -> None:
    """Per-minute size, codec, analysis mode and disk usage (v0.5)."""
    conn.execute("ALTER TABLE history ADD COLUMN mb_per_min REAL")
    conn.execute("ALTER TABLE history ADD COLUMN total_minutes REAL")
    conn.execute("ALTER TABLE history ADD COLUMN primary_codec TEXT DEFAULT 'Unknown'")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN mode TEXT NOT NULL DEFAULT 'full'")
    conn.execute(
        "ALTER TABLE analysis_summary ADD COLUMN outlier_metric TEXT NOT NULL "
        "DEFAULT 'avg_size_mb'"
    )
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN disk_total_gb REAL")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN disk_free_gb REAL")
    conn.execute("ALTER TABLE schedules ADD COLUMN mode TEXT NOT NULL DEFAULT 'full'")


def _migration_4_run_details(conn: sqlite3.Connection) -> None:
    """Recoverable space, who/what started an analysis and how long it took (v0.6)."""
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN recoverable_gb REAL")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN candidate_count INTEGER")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN triggered_by TEXT")
    conn.execute("ALTER TABLE analysis_summary ADD COLUMN duration_s REAL")
    conn.execute("ALTER TABLE schedules ADD COLUMN last_duration_s REAL")
    conn.execute("ALTER TABLE history ADD COLUMN potential_savings_gb REAL")
    conn.execute("ALTER TABLE history ADD COLUMN target_mb_per_min REAL")


MIGRATIONS = [
    _migration_1_multi_instance,
    _migration_2_schedule_status,
    _migration_3_media_metrics,
    _migration_4_run_details,
]


def _num(value) -> Optional[float]:
    """float, or None for missing / NaN values (stored as NULL)."""
    return None if value is None or pd.isna(value) else float(value)


def _now() -> str:
    return datetime.now().strftime(DATE_FORMAT)


class HistoryDatabase:
    """Manages SQLite database for historical analysis data."""

    def __init__(self, db_path: str = "sonarr_history.db"):
        self.db_path = Path(db_path)
        ensure_parent_dir(self.db_path)
        migrate(self.db_path, MIGRATIONS)

    def _read_df(self, query: str, params: tuple = ()) -> pd.DataFrame:
        with connect(self.db_path) as conn:
            return pd.read_sql_query(query, conn, params=params)

    def _read_dicts(self, query: str, params: tuple = ()) -> List[Dict]:
        with connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    # -------------------------------------------------------------------------
    # Analysis persistence
    # -------------------------------------------------------------------------

    def save_analysis(
        self,
        user_id: int,
        df: pd.DataFrame,
        stats: Dict,
        analysis_date: Optional[str] = None,
        overwrite: bool = False,
        instance_name: str = "default",
        mode: str = "full",
        disk_total_gb: Optional[float] = None,
        disk_free_gb: Optional[float] = None,
        recoverable_gb: Optional[float] = None,
        candidate_count: Optional[int] = None,
        source: str = "manual",
        triggered_by: Optional[str] = None,
        duration_s: Optional[float] = None,
    ) -> Tuple[bool, str]:
        try:
            if analysis_date is None:
                analysis_date = _now()

            key = (user_id, instance_name, analysis_date)
            with connect(self.db_path) as conn:
                exists = (
                    conn.execute(
                        "SELECT COUNT(*) FROM history "
                        "WHERE user_id=? AND instance_name=? AND analysis_date=?",
                        key,
                    ).fetchone()[0]
                    > 0
                )

                if exists and not overwrite:
                    return (
                        False,
                        f"Data for {analysis_date} already exists. Set overwrite=True to replace.",
                    )

                if exists:
                    conn.execute(
                        "DELETE FROM history "
                        "WHERE user_id=? AND instance_name=? AND analysis_date=?",
                        key,
                    )
                    conn.execute(
                        "DELETE FROM analysis_summary "
                        "WHERE user_id=? AND instance_name=? AND analysis_date=?",
                        key,
                    )

                series_data = [
                    (
                        user_id,
                        instance_name,
                        analysis_date,
                        int(row["series_id"]),
                        row["title"],
                        str(row.get("year", "N/A")),
                        row.get("status", "Unknown"),
                        int(row["episode_count"]),
                        float(row["total_size_gb"]),
                        float(row["avg_size_mb"]),
                        float(row["z_score"]),
                        1 if row["is_outlier"] else 0,
                        row.get("primary_quality", "Unknown"),
                        _num(row.get("mb_per_min")),
                        _num(row.get("total_minutes")),
                        row.get("primary_codec", "Unknown"),
                        _num(row.get("potential_savings_gb")),
                        _num(row.get("target_mb_per_min")),
                    )
                    for _, row in df.iterrows()
                ]

                conn.executemany(
                    """
                    INSERT INTO history (
                        user_id, instance_name, analysis_date, series_id, series_title,
                        year, status, episode_count, total_size_gb, avg_size_mb,
                        z_score, is_outlier, primary_quality, mb_per_min, total_minutes,
                        primary_codec, potential_savings_gb, target_mb_per_min
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    series_data,
                )

                conn.execute(
                    """
                    INSERT INTO analysis_summary (
                        user_id, instance_name, analysis_date, total_series, total_episodes,
                        total_storage_gb, mean_avg_size_mb, std_avg_size_mb,
                        outlier_count, outlier_percentage, mode, outlier_metric,
                        disk_total_gb, disk_free_gb, recoverable_gb, candidate_count,
                        source, triggered_by, duration_s
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        user_id,
                        instance_name,
                        analysis_date,
                        len(df),
                        int(df["episode_count"].sum()),
                        float(df["total_size_gb"].sum()),
                        # Always MB/episode, whichever metric flagged the outliers
                        _num(df["avg_size_mb"].mean()) or 0.0,
                        _num(df["avg_size_mb"].std()) or 0.0,
                        int(stats.get("outlier_count", 0)),
                        float(stats.get("outlier_percentage", 0)),
                        mode,
                        stats.get("metric", "avg_size_mb"),
                        _num(disk_total_gb),
                        _num(disk_free_gb),
                        _num(recoverable_gb),
                        candidate_count,
                        source,
                        triggered_by,
                        _num(duration_s),
                    ),
                )

            return True, f"Analysis saved successfully ({len(df)} series)"

        except Exception as e:
            logger.exception("Error saving analysis")
            return False, f"Error saving analysis: {str(e)}"

    def save_result(
        self,
        user_id: int,
        result,
        analysis_date: str,
        instance_name: str = "default",
        source: str = "manual",
        triggered_by: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Save an analysis.AnalysisResult (replacing any analysis at the same date).
        `source` is "manual" or "scheduled"; `triggered_by` the username for manual runs.
        """
        disk = result.disk
        full = result.mode == "full"
        return self.save_analysis(
            user_id,
            result.analysis_df,
            result.stats,
            analysis_date=analysis_date,
            overwrite=True,
            instance_name=instance_name,
            mode=result.mode,
            disk_total_gb=disk.total_gb if disk else None,
            disk_free_gb=disk.free_gb if disk else None,
            # Fast analyses cannot estimate savings: leave them unknown, not zero
            recoverable_gb=getattr(result, "recoverable_gb", None) if full else None,
            candidate_count=getattr(result, "candidate_count", None) if full else None,
            source=source,
            triggered_by=triggered_by,
            duration_s=getattr(result, "duration_s", None),
        )

    def get_analysis_dates(self, user_id: int, instance_name: str = "default") -> List[str]:
        try:
            with connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT DISTINCT analysis_date FROM history
                    WHERE user_id=? AND instance_name=?
                    ORDER BY analysis_date DESC
                    """,
                    (user_id, instance_name),
                ).fetchall()
            return [row[0] for row in rows]
        except Exception:
            logger.exception("Error getting dates")
            return []

    def load_analysis(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            df = self._read_df(
                """
                SELECT * FROM history
                WHERE user_id=? AND instance_name=? AND analysis_date=?
                ORDER BY avg_size_mb DESC
                """,
                (user_id, instance_name, analysis_date),
            )
            if len(df) == 0:
                return None
            df["is_outlier"] = df["is_outlier"].astype(bool)
            return df
        except Exception:
            logger.exception("Error loading analysis")
            return None

    def get_summary(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Optional[Dict]:
        try:
            rows = self._read_dicts(
                """
                SELECT user_id, instance_name, analysis_date, total_series, total_episodes,
                       total_storage_gb, mean_avg_size_mb, std_avg_size_mb,
                       outlier_count, outlier_percentage, mode, outlier_metric,
                       disk_total_gb, disk_free_gb, recoverable_gb, candidate_count,
                       source, triggered_by, duration_s
                FROM analysis_summary
                WHERE user_id=? AND instance_name=? AND analysis_date=?
                """,
                (user_id, instance_name, analysis_date),
            )
            return rows[0] if rows else None
        except Exception:
            logger.exception("Error getting summary")
            return None

    def compare_dates(
        self, user_id: int, date1: str, date2: str, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            query = """
                SELECT series_id, series_title, episode_count,
                       total_size_gb, avg_size_mb, is_outlier
                FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?
            """
            df1 = self._read_df(query, (user_id, instance_name, date1))
            df2 = self._read_df(query, (user_id, instance_name, date2))

            if len(df1) == 0 or len(df2) == 0:
                return None

            comparison = df1.merge(df2, on="series_id", how="outer", suffixes=("_old", "_new"))
            comparison["series_title"] = comparison["series_title_new"].fillna(
                comparison["series_title_old"]
            )
            comparison["episodes_change"] = (
                comparison["episode_count_new"].fillna(0)
                - comparison["episode_count_old"].fillna(0)
            ).astype(int)
            comparison["size_change_gb"] = comparison["total_size_gb_new"].fillna(0) - comparison[
                "total_size_gb_old"
            ].fillna(0)
            comparison["avg_size_change_mb"] = comparison["avg_size_mb_new"].fillna(0) - comparison[
                "avg_size_mb_old"
            ].fillna(0)
            comparison["size_change_pct"] = (
                comparison["size_change_gb"]
                / comparison["total_size_gb_old"].replace(0, float("nan"))
            ) * 100
            comparison["status"] = "existing"
            comparison.loc[comparison["episode_count_old"].isna(), "status"] = "new"
            comparison.loc[comparison["episode_count_new"].isna(), "status"] = "removed"
            comparison = comparison[
                [
                    "series_id",
                    "series_title",
                    "status",
                    "episode_count_old",
                    "episode_count_new",
                    "episodes_change",
                    "total_size_gb_old",
                    "total_size_gb_new",
                    "size_change_gb",
                    "size_change_pct",
                    "avg_size_mb_old",
                    "avg_size_mb_new",
                    "avg_size_change_mb",
                ]
            ]
            comparison["abs_size_change"] = comparison["size_change_gb"].abs()
            comparison = comparison.sort_values("abs_size_change", ascending=False).drop(
                "abs_size_change", axis=1
            )
            return comparison

        except Exception:
            logger.exception("Error comparing dates")
            return None

    _METRIC_COLUMNS: Dict[str, str] = {
        "total_size_gb": "total_size_gb",
        "avg_size_mb": "avg_size_mb",
        "episode_count": "episode_count",
    }
    ALLOWED_METRICS = frozenset(_METRIC_COLUMNS)

    def get_time_series(
        self,
        user_id: int,
        series_id: Optional[int] = None,
        metric: str = "total_size_gb",
        instance_name: str = "default",
    ) -> Optional[pd.DataFrame]:
        if metric not in self.ALLOWED_METRICS:
            logger.warning("Invalid metric '%s'. Allowed: %s", metric, self.ALLOWED_METRICS)
            return None
        try:
            col = self._METRIC_COLUMNS[metric]
            if series_id is not None:
                return self._read_df(
                    f"SELECT analysis_date, series_title, {col} FROM history "
                    "WHERE user_id=? AND instance_name=? AND series_id=? ORDER BY analysis_date",
                    (user_id, instance_name, series_id),
                )
            return self._read_df(
                f"SELECT analysis_date, SUM({col}) as {col} FROM history "
                "WHERE user_id=? AND instance_name=? GROUP BY analysis_date ORDER BY analysis_date",
                (user_id, instance_name),
            )
        except Exception:
            logger.exception("Error getting time series")
            return None

    def list_series(self, user_id: int, instance_name: str = "default") -> pd.DataFrame:
        """Distinct series that appear in this instance's history."""
        try:
            return self._read_df(
                """
                SELECT DISTINCT series_id, series_title FROM history
                WHERE user_id=? AND instance_name=? ORDER BY series_title
                """,
                (user_id, instance_name),
            )
        except Exception:
            logger.exception("Error listing series")
            return pd.DataFrame(columns=["series_id", "series_title"])

    def get_global_trends(
        self, user_id: int, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            return self._read_df(
                """
                SELECT * FROM analysis_summary
                WHERE user_id=? AND instance_name=?
                ORDER BY analysis_date
                """,
                (user_id, instance_name),
            )
        except Exception:
            logger.exception("Error getting trends")
            return None

    _GROUP_COLUMNS = {"codec": "primary_codec", "quality": "primary_quality"}

    def get_codec_trends(
        self, user_id: int, instance_name: str = "default", group_by: str = "codec"
    ) -> Optional[pd.DataFrame]:
        """
        Storage per analysis date grouped by codec or quality, as columns
        (analysis_date, group, series_count, total_size_gb). Fast-mode analyses are
        skipped: they carry no codec or quality information.
        """
        if group_by not in self._GROUP_COLUMNS:
            logger.warning("Invalid group_by '%s'", group_by)
            return None
        col = self._GROUP_COLUMNS[group_by]
        try:
            return self._read_df(
                f"""
                SELECT h.analysis_date, COALESCE(h.{col}, 'Unknown') AS "group",
                       COUNT(*) AS series_count,
                       SUM(h.total_size_gb) AS total_size_gb
                FROM history h
                JOIN analysis_summary s
                  ON s.user_id = h.user_id AND s.instance_name = h.instance_name
                 AND s.analysis_date = h.analysis_date
                WHERE h.user_id=? AND h.instance_name=? AND s.mode = 'full'
                GROUP BY h.analysis_date, "group"
                ORDER BY h.analysis_date
                """,
                (user_id, instance_name),
            )
        except Exception:
            logger.exception("Error getting codec trends")
            return None

    def delete_analysis(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            key = (user_id, instance_name, analysis_date)
            with connect(self.db_path) as conn:
                history_deleted = conn.execute(
                    "DELETE FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?",
                    key,
                ).rowcount
                conn.execute(
                    "DELETE FROM analysis_summary "
                    "WHERE user_id=? AND instance_name=? AND analysis_date=?",
                    key,
                )
            if history_deleted > 0:
                return True, f"Deleted analysis from {analysis_date}"
            return False, "No data found for this date"
        except Exception as e:
            logger.exception("Error deleting analysis")
            return False, f"Error deleting analysis: {str(e)}"

    def cleanup_old_data(
        self, user_id: int, days_to_keep: int = 90, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            cutoff_date = (datetime.now() - timedelta(days=days_to_keep)).strftime("%Y-%m-%d")
            key = (user_id, instance_name, cutoff_date)
            with connect(self.db_path) as conn:
                history_deleted = conn.execute(
                    "DELETE FROM history WHERE user_id=? AND instance_name=? AND analysis_date<?",
                    key,
                ).rowcount
                conn.execute(
                    "DELETE FROM analysis_summary "
                    "WHERE user_id=? AND instance_name=? AND analysis_date<?",
                    key,
                )
            return True, f"Cleaned up {history_deleted} old records (kept last {days_to_keep} days)"
        except Exception as e:
            logger.exception("Error cleaning up data")
            return False, f"Error cleaning up data: {str(e)}"

    def history_csv(self, user_id: int, instance_name: str = "default") -> Optional[bytes]:
        """Full history of an instance as CSV, built in memory for a download button."""
        try:
            df = self._read_df(
                """
                SELECT * FROM history
                WHERE user_id=? AND instance_name=?
                ORDER BY analysis_date, series_title
                """,
                (user_id, instance_name),
            )
            return df.to_csv(index=False).encode("utf-8")
        except Exception:
            logger.exception("Error exporting history")
            return None

    def delete_user_data(self, user_id: int, include_history: bool = True) -> None:
        """Remove a deleted user's schedules and, optionally, their analysis history."""
        tables = ["schedules"] + (["history", "analysis_summary"] if include_history else [])
        with connect(self.db_path) as conn:
            for table in tables:
                conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))

    # -------------------------------------------------------------------------
    # Schedule management
    # -------------------------------------------------------------------------

    def save_schedule(
        self,
        user_id: int,
        instance_name: str,
        frequency_hours: int,
        mode: str = "full",
    ) -> Tuple[bool, str]:
        try:
            next_run = (datetime.now() + timedelta(hours=frequency_hours)).strftime(DATE_FORMAT)
            with connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO schedules
                        (user_id, instance_name, frequency_hours, next_run, enabled, mode)
                    VALUES (?,?,?,?,1,?)
                    ON CONFLICT(user_id, instance_name) DO UPDATE SET
                        frequency_hours=excluded.frequency_hours,
                        next_run=excluded.next_run,
                        enabled=1,
                        mode=excluded.mode
                    """,
                    (user_id, instance_name, frequency_hours, next_run, mode),
                )
            return True, (
                f"Schedule saved: every {frequency_hours}h ({mode} analysis), "
                f"next run {next_run[:16]}"
            )
        except Exception as e:
            logger.exception("Error saving schedule")
            return False, f"Error saving schedule: {str(e)}"

    def get_schedule(self, user_id: int, instance_name: str) -> Optional[Dict]:
        try:
            rows = self._read_dicts(
                "SELECT * FROM schedules WHERE user_id=? AND instance_name=?",
                (user_id, instance_name),
            )
            return rows[0] if rows else None
        except Exception:
            logger.exception("Error getting schedule")
            return None

    def list_schedules(self, user_id: int) -> List[Dict]:
        try:
            return self._read_dicts(
                "SELECT * FROM schedules WHERE user_id=? ORDER BY instance_name", (user_id,)
            )
        except Exception:
            logger.exception("Error listing schedules")
            return []

    def delete_schedule(self, user_id: int, instance_name: str) -> Tuple[bool, str]:
        try:
            with connect(self.db_path) as conn:
                deleted = (
                    conn.execute(
                        "DELETE FROM schedules WHERE user_id=? AND instance_name=?",
                        (user_id, instance_name),
                    ).rowcount
                    > 0
                )
            return (True, "Schedule deleted") if deleted else (False, "Schedule not found")
        except Exception as e:
            logger.exception("Error deleting schedule")
            return False, f"Error deleting schedule: {str(e)}"

    def set_schedule_enabled(
        self, user_id: int, instance_name: str, enabled: bool
    ) -> Tuple[bool, str]:
        """Enable or pause a schedule. Re-enabling restarts the countdown from now."""
        try:
            with connect(self.db_path) as conn:
                if enabled:
                    cursor = conn.execute(
                        """
                        UPDATE schedules
                        SET enabled=1, next_run=datetime('now', 'localtime',
                                                         '+' || frequency_hours || ' hours')
                        WHERE user_id=? AND instance_name=?
                        """,
                        (user_id, instance_name),
                    )
                else:
                    cursor = conn.execute(
                        "UPDATE schedules SET enabled=0 WHERE user_id=? AND instance_name=?",
                        (user_id, instance_name),
                    )
                if cursor.rowcount == 0:
                    return False, "Schedule not found"
            return True, "Schedule enabled" if enabled else "Schedule paused"
        except Exception as e:
            logger.exception("Error updating schedule")
            return False, f"Error updating schedule: {str(e)}"

    def claim_due_schedules(self, now: Optional[datetime] = None) -> List[Dict]:
        """
        Atomically claim every enabled schedule whose next_run has passed.

        Claiming moves next_run forward before the analysis runs, so a schedule is
        never picked up twice and a failing analysis does not retry on every tick.
        """
        now = now or datetime.now()
        now_str = now.strftime(DATE_FORMAT)
        claimed: List[Dict] = []
        try:
            with connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                due = conn.execute(
                    "SELECT * FROM schedules WHERE enabled=1 AND next_run <= ?", (now_str,)
                ).fetchall()
                for row in due:
                    next_run = (now + timedelta(hours=row["frequency_hours"])).strftime(DATE_FORMAT)
                    cursor = conn.execute(
                        "UPDATE schedules SET next_run=? WHERE id=? AND next_run=?",
                        (next_run, row["id"], row["next_run"]),
                    )
                    if cursor.rowcount == 1:
                        claimed.append({**dict(row), "next_run": next_run})
        except Exception:
            logger.exception("Error claiming due schedules")
        return claimed

    def record_schedule_result(
        self,
        user_id: int,
        instance_name: str,
        ok: bool,
        error: Optional[str] = None,
        duration_s: Optional[float] = None,
    ) -> None:
        try:
            with connect(self.db_path) as conn:
                conn.execute(
                    """
                    UPDATE schedules
                    SET last_run=?, last_status=?, last_error=?, last_duration_s=?
                    WHERE user_id=? AND instance_name=?
                    """,
                    (
                        _now(),
                        "ok" if ok else "error",
                        error,
                        _num(duration_s),
                        user_id,
                        instance_name,
                    ),
                )
        except Exception:
            logger.exception("Error recording schedule result")
