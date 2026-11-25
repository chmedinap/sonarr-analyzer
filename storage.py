"""
Storage module for managing historical analysis data in SQLite.
Provides functions to save, load, and compare analysis results over time.
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd


class HistoryDatabase:
    """Manages SQLite database for historical analysis data."""

    def __init__(self, db_path: str = "sonarr_history.db"):
        self.db_path = Path(db_path)
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError as e:
            raise PermissionError(
                f"Cannot create directory {self.db_path.parent}. "
                f"Please ensure the data directory is writable by UID 1000 (appuser). "
                f"For bind mounts, run: sudo chown -R 1000:1000 /path/to/data"
            ) from e
        self._init_database()

    def _init_database(self):
        """Create or migrate database tables."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("""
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
        """)

        cursor.execute("""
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
        """)

        cursor.execute("""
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
        """)

        # Migrate existing tables — add new columns if missing
        self._migrate_columns(cursor)

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_history_date ON history(analysis_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_history_series ON history(series_id, analysis_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_history_instance ON history(user_id, instance_name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_summary_instance ON analysis_summary(user_id, instance_name)")

        conn.commit()
        conn.close()

    def _migrate_columns(self, cursor):
        """Add new columns to existing tables without breaking old data."""
        history_cols = {row[1] for row in cursor.execute("PRAGMA table_info(history)")}
        if "primary_quality" not in history_cols:
            cursor.execute("ALTER TABLE history ADD COLUMN primary_quality TEXT DEFAULT 'Unknown'")
        if "instance_name" not in history_cols:
            cursor.execute("ALTER TABLE history ADD COLUMN instance_name TEXT NOT NULL DEFAULT 'default'")

        summary_cols = {row[1] for row in cursor.execute("PRAGMA table_info(analysis_summary)")}
        if "instance_name" not in summary_cols:
            cursor.execute("ALTER TABLE analysis_summary ADD COLUMN instance_name TEXT NOT NULL DEFAULT 'default'")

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
    ) -> Tuple[bool, str]:
        try:
            if analysis_date is None:
                analysis_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            cursor.execute(
                "SELECT COUNT(*) FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?",
                (user_id, instance_name, analysis_date),
            )
            exists = cursor.fetchone()[0] > 0

            if exists and not overwrite:
                conn.close()
                return False, f"Data for {analysis_date} already exists. Set overwrite=True to replace."

            if exists and overwrite:
                cursor.execute(
                    "DELETE FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?",
                    (user_id, instance_name, analysis_date),
                )
                cursor.execute(
                    "DELETE FROM analysis_summary WHERE user_id=? AND instance_name=? AND analysis_date=?",
                    (user_id, instance_name, analysis_date),
                )

            series_data = []
            for _, row in df.iterrows():
                series_data.append((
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
                ))

            cursor.executemany("""
                INSERT INTO history (
                    user_id, instance_name, analysis_date, series_id, series_title,
                    year, status, episode_count, total_size_gb, avg_size_mb,
                    z_score, is_outlier, primary_quality
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, series_data)

            cursor.execute("""
                INSERT INTO analysis_summary (
                    user_id, instance_name, analysis_date, total_series, total_episodes,
                    total_storage_gb, mean_avg_size_mb, std_avg_size_mb,
                    outlier_count, outlier_percentage
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                user_id, instance_name, analysis_date,
                len(df),
                int(df["episode_count"].sum()),
                float(df["total_size_gb"].sum()),
                float(stats.get("mean", 0)),
                float(stats.get("std", 0)),
                int(stats.get("outlier_count", 0)),
                float(stats.get("outlier_percentage", 0)),
            ))

            conn.commit()
            conn.close()
            return True, f"Analysis saved successfully ({len(df)} series)"

        except Exception as e:
            return False, f"Error saving analysis: {str(e)}"

    def get_analysis_dates(self, user_id: int, instance_name: str = "default") -> List[str]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT analysis_date FROM history
                WHERE user_id=? AND instance_name=?
                ORDER BY analysis_date DESC
            """, (user_id, instance_name))
            dates = [row[0] for row in cursor.fetchall()]
            conn.close()
            return dates
        except Exception as e:
            print(f"Error getting dates: {e}")
            return []

    def load_analysis(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM history
                WHERE user_id=? AND instance_name=? AND analysis_date=?
                ORDER BY avg_size_mb DESC
            """, conn, params=(user_id, instance_name, analysis_date))
            conn.close()
            if len(df) == 0:
                return None
            df["is_outlier"] = df["is_outlier"].astype(bool)
            return df
        except Exception as e:
            print(f"Error loading analysis: {e}")
            return None

    def get_summary(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Optional[Dict]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM analysis_summary
                WHERE user_id=? AND instance_name=? AND analysis_date=?
            """, conn, params=(user_id, instance_name, analysis_date))
            conn.close()
            if len(df) == 0:
                return None
            row = df.iloc[0]
            return {
                "user_id": row["user_id"],
                "instance_name": row["instance_name"],
                "analysis_date": row["analysis_date"],
                "total_series": row["total_series"],
                "total_episodes": row["total_episodes"],
                "total_storage_gb": row["total_storage_gb"],
                "mean_avg_size_mb": row["mean_avg_size_mb"],
                "std_avg_size_mb": row["std_avg_size_mb"],
                "outlier_count": row["outlier_count"],
                "outlier_percentage": row["outlier_percentage"],
            }
        except Exception as e:
            print(f"Error getting summary: {e}")
            return None

    def compare_dates(
        self, user_id: int, date1: str, date2: str, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            conn = sqlite3.connect(self.db_path)
            df1 = pd.read_sql_query("""
                SELECT series_id, series_title, episode_count,
                       total_size_gb, avg_size_mb, is_outlier
                FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?
            """, conn, params=(user_id, instance_name, date1))

            df2 = pd.read_sql_query("""
                SELECT series_id, series_title, episode_count,
                       total_size_gb, avg_size_mb, is_outlier
                FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?
            """, conn, params=(user_id, instance_name, date2))
            conn.close()

            if len(df1) == 0 or len(df2) == 0:
                return None

            comparison = df1.merge(df2, on="series_id", how="outer", suffixes=("_old", "_new"))
            comparison["series_title"] = comparison["series_title_new"].fillna(comparison["series_title_old"])
            comparison["episodes_change"] = (
                comparison["episode_count_new"].fillna(0) - comparison["episode_count_old"].fillna(0)
            ).astype(int)
            comparison["size_change_gb"] = (
                comparison["total_size_gb_new"].fillna(0) - comparison["total_size_gb_old"].fillna(0)
            )
            comparison["avg_size_change_mb"] = (
                comparison["avg_size_mb_new"].fillna(0) - comparison["avg_size_mb_old"].fillna(0)
            )
            comparison["size_change_pct"] = (
                comparison["size_change_gb"]
                / comparison["total_size_gb_old"].replace(0, float("nan"))
            ) * 100
            comparison["status"] = "existing"
            comparison.loc[comparison["episode_count_old"].isna(), "status"] = "new"
            comparison.loc[comparison["episode_count_new"].isna(), "status"] = "removed"
            comparison = comparison[[
                "series_id", "series_title", "status",
                "episode_count_old", "episode_count_new", "episodes_change",
                "total_size_gb_old", "total_size_gb_new", "size_change_gb",
                "size_change_pct", "avg_size_mb_old", "avg_size_mb_new", "avg_size_change_mb",
            ]]
            comparison["abs_size_change"] = comparison["size_change_gb"].abs()
            comparison = comparison.sort_values("abs_size_change", ascending=False).drop("abs_size_change", axis=1)
            return comparison

        except Exception as e:
            print(f"Error comparing dates: {e}")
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
            print(f"Invalid metric '{metric}'. Allowed: {self.ALLOWED_METRICS}")
            return None
        try:
            col = self._METRIC_COLUMNS[metric]
            conn = sqlite3.connect(self.db_path)
            if series_id is not None:
                query = (
                    f"SELECT analysis_date, series_title, {col} "
                    "FROM history WHERE user_id=? AND instance_name=? AND series_id=? ORDER BY analysis_date"
                )
                df = pd.read_sql_query(query, conn, params=(user_id, instance_name, series_id))
            else:
                query = (
                    f"SELECT analysis_date, SUM({col}) as {col} "
                    "FROM history WHERE user_id=? AND instance_name=? GROUP BY analysis_date ORDER BY analysis_date"
                )
                df = pd.read_sql_query(query, conn, params=(user_id, instance_name))
            conn.close()
            return df
        except Exception as e:
            print(f"Error getting time series: {e}")
            return None

    def get_global_trends(
        self, user_id: int, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM analysis_summary
                WHERE user_id=? AND instance_name=?
                ORDER BY analysis_date
            """, conn, params=(user_id, instance_name))
            conn.close()
            return df
        except Exception as e:
            print(f"Error getting trends: {e}")
            return None

    def get_codec_trends(
        self, user_id: int, instance_name: str = "default"
    ) -> Optional[pd.DataFrame]:
        """Return storage grouped by primary_quality and analysis_date."""
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT analysis_date, primary_quality,
                       COUNT(*) as series_count,
                       SUM(total_size_gb) as total_size_gb
                FROM history
                WHERE user_id=? AND instance_name=? AND primary_quality IS NOT NULL
                GROUP BY analysis_date, primary_quality
                ORDER BY analysis_date
            """, conn, params=(user_id, instance_name))
            conn.close()
            return df
        except Exception as e:
            print(f"Error getting codec trends: {e}")
            return None

    def delete_analysis(
        self, user_id: int, analysis_date: str, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM history WHERE user_id=? AND instance_name=? AND analysis_date=?",
                (user_id, instance_name, analysis_date),
            )
            history_deleted = cursor.rowcount
            cursor.execute(
                "DELETE FROM analysis_summary WHERE user_id=? AND instance_name=? AND analysis_date=?",
                (user_id, instance_name, analysis_date),
            )
            conn.commit()
            conn.close()
            if history_deleted > 0:
                return True, f"Deleted analysis from {analysis_date}"
            return False, "No data found for this date"
        except Exception as e:
            return False, f"Error deleting analysis: {str(e)}"

    def cleanup_old_data(
        self, user_id: int, days_to_keep: int = 90, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            cutoff_date = (datetime.now() - timedelta(days=days_to_keep)).strftime("%Y-%m-%d")
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM history WHERE user_id=? AND instance_name=? AND analysis_date<?",
                (user_id, instance_name, cutoff_date),
            )
            history_deleted = cursor.rowcount
            cursor.execute(
                "DELETE FROM analysis_summary WHERE user_id=? AND instance_name=? AND analysis_date<?",
                (user_id, instance_name, cutoff_date),
            )
            conn.commit()
            conn.close()
            return True, f"Cleaned up {history_deleted} old records (kept last {days_to_keep} days)"
        except Exception as e:
            return False, f"Error cleaning up data: {str(e)}"

    def export_to_csv(
        self, user_id: int, output_path: str, instance_name: str = "default"
    ) -> Tuple[bool, str]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM history
                WHERE user_id=? AND instance_name=?
                ORDER BY analysis_date, series_title
            """, conn, params=(user_id, instance_name))
            conn.close()
            df.to_csv(output_path, index=False)
            return True, f"Exported {len(df)} records to {output_path}"
        except Exception as e:
            return False, f"Error exporting: {str(e)}"

    # -------------------------------------------------------------------------
    # Schedule management
    # -------------------------------------------------------------------------

    def save_schedule(
        self,
        user_id: int,
        instance_name: str,
        frequency_hours: int,
    ) -> Tuple[bool, str]:
        try:
            next_run = (datetime.now() + timedelta(hours=frequency_hours)).strftime("%Y-%m-%d %H:%M:%S")
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO schedules (user_id, instance_name, frequency_hours, next_run, enabled)
                VALUES (?,?,?,?,1)
                ON CONFLICT(user_id, instance_name) DO UPDATE SET
                    frequency_hours=excluded.frequency_hours,
                    next_run=excluded.next_run,
                    enabled=1
            """, (user_id, instance_name, frequency_hours, next_run))
            conn.commit()
            conn.close()
            return True, f"Schedule saved: every {frequency_hours}h, next run {next_run[:16]}"
        except Exception as e:
            return False, f"Error saving schedule: {str(e)}"

    def get_schedule(self, user_id: int, instance_name: str) -> Optional[Dict]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM schedules WHERE user_id=? AND instance_name=?
            """, conn, params=(user_id, instance_name))
            conn.close()
            if len(df) == 0:
                return None
            row = df.iloc[0]
            return row.to_dict()
        except Exception as e:
            print(f"Error getting schedule: {e}")
            return None

    def list_schedules(self, user_id: int) -> List[Dict]:
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM schedules WHERE user_id=? ORDER BY instance_name
            """, conn, params=(user_id,))
            conn.close()
            return df.to_dict("records")
        except Exception as e:
            print(f"Error listing schedules: {e}")
            return []

    def delete_schedule(self, user_id: int, instance_name: str) -> Tuple[bool, str]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM schedules WHERE user_id=? AND instance_name=?",
                (user_id, instance_name),
            )
            deleted = cursor.rowcount > 0
            conn.commit()
            conn.close()
            return (True, "Schedule deleted") if deleted else (False, "Schedule not found")
        except Exception as e:
            return False, f"Error deleting schedule: {str(e)}"

    def get_due_schedules(self) -> List[Dict]:
        """Return all enabled schedules whose next_run is in the past."""
        try:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query("""
                SELECT * FROM schedules
                WHERE enabled=1 AND next_run <= ?
            """, conn, params=(now,))
            conn.close()
            return df.to_dict("records")
        except Exception as e:
            print(f"Error getting due schedules: {e}")
            return []

    def claim_due_schedule(self, user_id: int, instance_name: str) -> bool:
        """Move next_run forward if the schedule is due. True means this caller owns the run.

        One UPDATE, so two sessions can never both claim the same run, and a
        failed run waits for the next slot instead of retrying on every page load.
        """
        try:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE schedules
                SET last_run=?, next_run=strftime('%Y-%m-%d %H:%M:%S', ?, '+' || frequency_hours || ' hours')
                WHERE user_id=? AND instance_name=? AND enabled=1 AND next_run<=?
            """, (now, now, user_id, instance_name, now))
            claimed = cursor.rowcount == 1
            conn.commit()
            conn.close()
            return claimed
        except Exception as e:
            print(f"Error claiming schedule: {e}")
            return False

    def update_schedule_last_run(self, user_id: int, instance_name: str) -> None:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT frequency_hours FROM schedules WHERE user_id=? AND instance_name=?
            """, (user_id, instance_name))
            row = cursor.fetchone()
            if row:
                freq = row[0]
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                next_run = (datetime.now() + timedelta(hours=freq)).strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute("""
                    UPDATE schedules SET last_run=?, next_run=? WHERE user_id=? AND instance_name=?
                """, (now, next_run, user_id, instance_name))
                conn.commit()
            conn.close()
        except Exception as e:
            print(f"Error updating last run: {e}")
