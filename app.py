"""
Sonarr Analyzer v0.4
Analyzes average file size per episode for TV series managed by Sonarr.
Features: multi-instance, dashboard, episode breakdown, codec distribution,
          storage forecast, scheduled analysis, and user profile.
"""

import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

from auth import UserManager
from security import TokenManager
from storage import HistoryDatabase

st.set_page_config(
    page_title="Sonarr Analyzer", page_icon="📊", layout="wide", initial_sidebar_state="expanded"
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_TIMEOUT = 10
DEFAULT_Z_THRESHOLD = 2.0
MAX_RETRIES = 2
MAX_RESPONSE_SIZE = 200 * 1024 * 1024

DB_PATH = "data/sonarr_history.db"
USER_DB_PATH = "data/users.db"
TOKEN_DB_PATH = "data/tokens.db"
MASTER_KEY_PATH = "data/.master.key"

Path("data").mkdir(exist_ok=True)

if "user_manager" not in st.session_state:
    st.session_state.user_manager = UserManager(USER_DB_PATH)
if "token_manager" not in st.session_state:
    st.session_state.token_manager = TokenManager(TOKEN_DB_PATH, MASTER_KEY_PATH)
if "history_db" not in st.session_state:
    st.session_state.history_db = HistoryDatabase(DB_PATH)

st.markdown("""
<style>
    div[data-testid="stMetricValue"] { font-size: 28px; }
    .metric-positive { color: #28a745; }
    .metric-negative { color: #dc3545; }
</style>
""", unsafe_allow_html=True)


# ===========================================================================
# AUTH HELPERS
# ===========================================================================

def logout():
    for key in ["logged_in", "user", "current_sonarr_url", "current_api_key",
                "current_instance", "sidebar_delta"]:
        st.session_state.pop(key, None)
    st.rerun()


def is_logged_in() -> bool:
    return st.session_state.get("logged_in", False) and st.session_state.get("user") is not None


def is_admin() -> bool:
    return is_logged_in() and st.session_state.user.get("role") == "admin"


def current_instance() -> str:
    return st.session_state.get("current_instance", "default")


def load_user_token(instance_name: str = "default"):
    if not is_logged_in():
        return
    user_id = st.session_state.user["id"]
    ok, data, _ = st.session_state.token_manager.load_token(user_id, instance_name)
    if ok:
        st.session_state.current_sonarr_url = data["sonarr_url"]
        st.session_state.current_api_key = data["api_token"]
        st.session_state.current_instance = instance_name


# ===========================================================================
# SONARR API
# ===========================================================================

def validate_url(url: str) -> Tuple[bool, str, str, str]:
    """Returns (is_valid, sanitized_url, error, warning)."""
    if not url:
        return False, "", "URL cannot be empty", ""
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        if "://" in url:
            return False, "", "Only HTTP and HTTPS schemes are allowed", ""
        url = "http://" + url
        return True, url, "", "No scheme provided, defaulting to HTTP. Consider using HTTPS for security."
    return True, url, "", ""


def test_sonarr_connection(base_url: str, api_key: str, timeout: int = DEFAULT_TIMEOUT) -> Tuple[bool, str]:
    is_valid, base_url, error, _ = validate_url(base_url)
    if not is_valid:
        return False, f"Invalid URL: {error}"
    url = f"{base_url}/api/v3/system/status"
    try:
        response = requests.get(url, headers={"X-Api-Key": api_key}, timeout=timeout)
        if response.status_code == 401:
            return False, "Authentication failed: Invalid API key"
        if response.status_code == 403:
            return False, "Access forbidden: Check API key permissions"
        response.raise_for_status()
        data = response.json()
        return True, f"Connected to {data.get('appName','Sonarr')} v{data.get('version','?')}"
    except requests.exceptions.Timeout:
        return False, f"Connection timed out after {timeout}s"
    except requests.exceptions.ConnectionError:
        return False, "Connection failed: Check URL and network connectivity"
    except Exception as e:
        return False, f"Error: {str(e)}"


def fetch_sonarr_data(
    endpoint: str, base_url: str, api_key: str,
    timeout: int = DEFAULT_TIMEOUT, params: Optional[Dict] = None,
) -> Tuple[Optional[List[Dict]], Optional[str]]:
    url = f"{base_url}/{endpoint}"
    with requests.Session() as session:
        session.headers.update({"X-Api-Key": api_key})
        for attempt in range(MAX_RETRIES):
            try:
                response = session.get(url, timeout=timeout, params=params, stream=False)
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_RESPONSE_SIZE:
                    return None, f"Response too large: {int(content_length)/(1024**2):.2f} MB"
                if response.status_code == 401:
                    return None, "❌ Authentication failed: Invalid API key"
                elif response.status_code == 403:
                    return None, "❌ Access forbidden: Check API key permissions"
                elif response.status_code == 404:
                    return None, "❌ Endpoint not found: Check Sonarr URL and version"
                elif response.status_code >= 500:
                    return None, f"❌ Sonarr server error: {response.status_code}"
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, list):
                    return None, f"Unexpected response format: expected list, got {type(data).__name__}"
                return data, None
            except requests.exceptions.Timeout:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(1)
                    continue
                return None, f"⏱️ Request timeout after {timeout}s"
            except requests.exceptions.ConnectionError:
                return None, "🔌 Connection failed: Check URL and network connectivity"
            except requests.exceptions.RequestException as e:
                return None, f"❌ Request error: {str(e)}"
            except json.JSONDecodeError:
                return None, "❌ Invalid JSON response from Sonarr"
    return None, "Failed after multiple retries"


def fetch_all_episode_files(
    series_data: List[Dict], base_url: str, api_key: str, timeout: int
) -> Tuple[Optional[pd.DataFrame], List[str], Optional[str]]:
    all_episode_files: List[Dict] = []
    failed_series: List[str] = []
    progress_bar = st.progress(0)
    status_text = st.empty()
    total = len(series_data)

    for idx, series in enumerate(series_data):
        series_id = series.get("id")
        series_title = series.get("title", "Unknown")
        if series_id is None:
            failed_series.append(series_title)
            continue
        progress_bar.progress((idx + 1) / total)
        status_text.text(f"Processing {idx+1}/{total}: {series_title}")
        episode_files, error = fetch_sonarr_data(
            "api/v3/episodefile", base_url, api_key, timeout, {"seriesId": series_id}
        )
        if error:
            failed_series.append(series_title)
            continue
        if episode_files:
            for ef in episode_files:
                all_episode_files.append({
                    "episode_file_id": ef.get("id"),
                    "series_id": ef.get("seriesId"),
                    "size_bytes": ef.get("size", 0),
                    "quality": ef.get("quality", {}).get("quality", {}).get("name", "Unknown"),
                    "relative_path": ef.get("relativePath", ""),
                    "season_number": ef.get("seasonNumber", 0),
                })

    progress_bar.empty()
    status_text.empty()
    if not all_episode_files:
        return None, failed_series, "No episode files found in any series"
    return pd.DataFrame(all_episode_files), failed_series, None


def compute_metrics(series_df: pd.DataFrame, episodefile_df: pd.DataFrame) -> pd.DataFrame:
    series_stats = (
        episodefile_df.groupby("series_id")
        .agg(episode_count=("episode_file_id", "count"), total_size_bytes=("size_bytes", "sum"))
        .reset_index()
    )
    series_stats["total_size_gb"] = series_stats["total_size_bytes"] / (1024 ** 3)
    series_stats["avg_size_mb"] = (series_stats["total_size_bytes"] / series_stats["episode_count"]) / (1024 ** 2)

    quality_per_series = (
        episodefile_df.groupby("series_id")["quality"]
        .agg(lambda x: x.mode().iloc[0] if len(x) > 0 else "Unknown")
        .reset_index()
        .rename(columns={"quality": "primary_quality"})
    )
    series_stats = series_stats.merge(quality_per_series, on="series_id", how="left")

    analysis_df = series_df.merge(series_stats, on="series_id", how="left")
    analysis_df["episode_count"] = analysis_df["episode_count"].fillna(0).astype(int)
    analysis_df["total_size_gb"] = analysis_df["total_size_gb"].fillna(0)
    analysis_df["avg_size_mb"] = analysis_df["avg_size_mb"].fillna(0)
    analysis_df["primary_quality"] = analysis_df["primary_quality"].fillna("Unknown")
    return analysis_df[analysis_df["episode_count"] > 0].copy()


def detect_outliers(
    df: pd.DataFrame, z_threshold: float = 2.0, absolute_threshold: Optional[float] = None
) -> Tuple[pd.DataFrame, Dict[str, float]]:
    if len(df) == 0:
        return df, {}
    mean_size = df["avg_size_mb"].mean()
    std_size = df["avg_size_mb"].std()
    df["z_score"] = (df["avg_size_mb"] - mean_size) / std_size if std_size > 0 else 0
    z_outlier_threshold = mean_size + z_threshold * std_size
    df["is_outlier"] = df["avg_size_mb"] > z_outlier_threshold
    if absolute_threshold is not None:
        df["is_outlier"] = df["is_outlier"] | (df["avg_size_mb"] > absolute_threshold)
    stats = {
        "mean": mean_size, "std": std_size, "z_threshold": z_outlier_threshold,
        "outlier_count": int(df["is_outlier"].sum()),
        "outlier_percentage": (df["is_outlier"].sum() / len(df) * 100) if len(df) > 0 else 0,
    }
    return df, stats


# ===========================================================================
# SCHEDULED ANALYSIS (passive — runs on page load when due)
# ===========================================================================

def run_scheduled_analyses():
    """Check for due scheduled analyses and run them headlessly."""
    if not is_logged_in():
        return
    db = st.session_state.history_db
    token_mgr = st.session_state.token_manager
    due = db.get_due_schedules()
    for schedule in due:
        user_id = int(schedule["user_id"])
        instance_name = schedule["instance_name"]
        ok, creds, _ = token_mgr.load_token(user_id, instance_name)
        if not ok:
            continue
        try:
            series_data, error = fetch_sonarr_data(
                "api/v3/series", creds["sonarr_url"], creds["api_token"], DEFAULT_TIMEOUT
            )
            if error or not series_data:
                continue
            series_df = pd.DataFrame([{
                "series_id": s.get("id"), "title": s.get("title", "Unknown"),
                "year": s.get("year", "N/A"), "status": s.get("status", "Unknown"),
            } for s in series_data])
            all_files: List[Dict] = []
            for series in series_data:
                sid = series.get("id")
                if sid is None:
                    continue
                eps, err = fetch_sonarr_data(
                    "api/v3/episodefile", creds["sonarr_url"], creds["api_token"],
                    DEFAULT_TIMEOUT, {"seriesId": sid}
                )
                if err or not eps:
                    continue
                for ef in eps:
                    all_files.append({
                        "episode_file_id": ef.get("id"), "series_id": ef.get("seriesId"),
                        "size_bytes": ef.get("size", 0),
                        "quality": ef.get("quality", {}).get("quality", {}).get("name", "Unknown"),
                        "relative_path": ef.get("relativePath", ""),
                        "season_number": ef.get("seasonNumber", 0),
                    })
            if not all_files:
                continue
            episodefile_df = pd.DataFrame(all_files)
            analysis_df = compute_metrics(series_df, episodefile_df)
            analysis_df, stats = detect_outliers(analysis_df)
            db.save_analysis(user_id, analysis_df, stats, overwrite=True, instance_name=instance_name)
            db.update_schedule_last_run(user_id, instance_name)
        except Exception:
            pass


# ===========================================================================
# PAGES
# ===========================================================================

def show_first_run_page():
    st.title("🚀 Welcome to Sonarr Analyzer v0.4")
    st.markdown("### First Time Setup\nNo administrator account exists yet. Please create your admin account.")
    st.markdown("---")
    st.markdown("### Create Administrator Account")
    col1, col2 = st.columns(2)
    with col1:
        username = st.text_input("Username", placeholder="admin")
    with col2:
        password = st.text_input("Password", type="password")
    password_confirm = st.text_input("Confirm Password", type="password")
    if st.button("Create Admin Account", type="primary"):
        if not username or not password:
            st.error("Please fill in all fields")
        elif len(username) < 3:
            st.error("Username must be at least 3 characters")
        elif len(password) < 8:
            st.error("Password must be at least 8 characters")
        elif password != password_confirm:
            st.error("Passwords do not match")
        else:
            ok, msg = st.session_state.user_manager.create_user(username, password, "admin")
            if ok:
                st.success("✅ Admin account created! Please login.")
                time.sleep(2)
                st.rerun()
            else:
                st.error(f"Failed: {msg}")


def show_login_page():
    st.title("🔐 Login to Sonarr Analyzer")
    username = st.text_input("Username")
    password = st.text_input("Password", type="password")
    if st.button("Login", type="primary"):
        if not username or not password:
            st.error("Please enter both username and password")
        else:
            ok, user, msg = st.session_state.user_manager.authenticate(username, password)
            if ok:
                st.session_state.logged_in = True
                st.session_state.user = user
                instances = st.session_state.token_manager.list_instances(user["id"])
                if instances:
                    load_user_token(instances[0]["instance_name"])
                st.success(f"✅ Welcome back, {user['username']}!")
                time.sleep(1)
                st.rerun()
            else:
                st.error(f"Login failed: {msg}")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

def show_dashboard_page():
    st.title("🏠 Dashboard")
    user_id = st.session_state.user["id"]
    inst = current_instance()
    db = st.session_state.history_db

    dates = db.get_analysis_dates(user_id, inst)
    if not dates:
        st.info("📭 No analysis data yet. Go to **🔍 Analysis** to run your first analysis.")
        return

    latest_summary = db.get_summary(user_id, dates[0], inst)
    trends = db.get_global_trends(user_id, inst)

    # Top KPIs
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Total Series", latest_summary.get("total_series", 0))
    with col2:
        st.metric("Total Episodes", f"{latest_summary.get('total_episodes', 0):,}")
    with col3:
        st.metric("Total Storage", f"{latest_summary.get('total_storage_gb', 0):.2f} GB")
    with col4:
        st.metric("Avg Size/Ep", f"{latest_summary.get('mean_avg_size_mb', 0):.2f} MB")
    with col5:
        st.metric("Outliers", latest_summary.get("outlier_count", 0))

    st.markdown(f"**Latest analysis:** {dates[0][:16]}  ·  **Instance:** `{inst}`")
    st.markdown("---")

    # Delta vs previous
    if len(dates) >= 2:
        comparison = db.compare_dates(user_id, dates[1], dates[0], inst)
        if comparison is not None:
            new_s = len(comparison[comparison["status"] == "new"])
            removed_s = len(comparison[comparison["status"] == "removed"])
            storage_delta = comparison["size_change_gb"].sum()

            st.subheader("📊 Since Previous Analysis")
            dc1, dc2, dc3, dc4 = st.columns(4)
            with dc1:
                st.metric("New Series", new_s, delta=f"+{new_s}" if new_s else None)
            with dc2:
                st.metric("Removed Series", removed_s, delta=f"-{removed_s}" if removed_s else None, delta_color="inverse")
            with dc3:
                st.metric("Storage Change", f"{abs(storage_delta):.2f} GB",
                          delta=f"{storage_delta:+.2f} GB",
                          delta_color="inverse" if storage_delta > 0 else "normal")
            with dc4:
                prev_summary = db.get_summary(user_id, dates[1], inst)
                if prev_summary:
                    outlier_delta = latest_summary.get("outlier_count", 0) - prev_summary.get("outlier_count", 0)
                    st.metric("Outlier Change", latest_summary.get("outlier_count", 0),
                              delta=f"{outlier_delta:+d}" if outlier_delta != 0 else None,
                              delta_color="inverse")

            # Top 5 changes
            st.subheader("🔝 Top 5 Storage Changes")
            top5 = comparison.nlargest(5, "size_change_gb")[["series_title", "size_change_gb", "episodes_change", "status"]]
            top5["size_change_gb"] = top5["size_change_gb"].round(2)
            top5.columns = ["Series", "Size Change (GB)", "Episode Change", "Status"]
            st.dataframe(top5, use_container_width=True)

    st.markdown("---")

    # Storage evolution chart
    if trends is not None and len(trends) > 1:
        st.subheader("📈 Storage Evolution")
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=trends["analysis_date"], y=trends["total_storage_gb"].round(2),
            mode="lines+markers", name="Storage (GB)",
            line=dict(color="#3498db", width=3), fill="tozeroy", fillcolor="rgba(52,152,219,0.1)"
        ))
        fig.update_layout(xaxis_title="Date", yaxis_title="Total Storage (GB)", height=350)
        st.plotly_chart(fig, use_container_width=True)

    # All analyses table
    st.subheader("📅 All Analyses")
    if trends is not None and len(trends) > 0:
        disp = trends[["analysis_date", "total_series", "total_episodes",
                        "total_storage_gb", "mean_avg_size_mb", "outlier_count"]].copy()
        disp["total_storage_gb"] = disp["total_storage_gb"].round(2)
        disp["mean_avg_size_mb"] = disp["mean_avg_size_mb"].round(2)
        disp.columns = ["Date", "Series", "Episodes", "Storage (GB)", "Avg MB/ep", "Outliers"]
        st.dataframe(disp.sort_values("Date", ascending=False), use_container_width=True)


# ---------------------------------------------------------------------------
# Profile / Change Password
# ---------------------------------------------------------------------------

def show_profile_page():
    st.title("👤 My Profile")
    user = st.session_state.user
    user_mgr = st.session_state.user_manager

    col1, col2 = st.columns(2)
    with col1:
        st.markdown(f"**Username:** {user['username']}")
        st.markdown(f"**Role:** {user['role'].upper()}")
    with col2:
        full = user_mgr.get_user(user["id"])
        if full:
            st.markdown(f"**Member since:** {full['created_at'][:10]}")
            last = full.get("last_login")
            st.markdown(f"**Last login:** {last[:16] if last else 'N/A'}")

    st.markdown("---")
    st.subheader("🔒 Change Password")

    current_pw = st.text_input("Current password", type="password", key="cp_current")
    new_pw = st.text_input("New password", type="password", key="cp_new",
                           help="Minimum 8 characters")
    confirm_pw = st.text_input("Confirm new password", type="password", key="cp_confirm")

    if st.button("Update Password", type="primary"):
        if not current_pw or not new_pw or not confirm_pw:
            st.error("Please fill in all fields")
        elif len(new_pw) < 8:
            st.error("New password must be at least 8 characters")
        elif new_pw != confirm_pw:
            st.error("New passwords do not match")
        else:
            # Verify current password first
            ok, _, msg = user_mgr.authenticate(user["username"], current_pw)
            if not ok:
                st.error("Current password is incorrect")
            else:
                ok2, msg2 = user_mgr.update_password(user["id"], new_pw)
                if ok2:
                    st.success("✅ Password updated successfully!")
                else:
                    st.error(f"Failed: {msg2}")


# ---------------------------------------------------------------------------
# Configuration (multi-instance)
# ---------------------------------------------------------------------------

def show_token_config_page():
    st.title("🔑 Sonarr Configuration")
    user_id = st.session_state.user["id"]
    username = st.session_state.user["username"]
    token_mgr = st.session_state.token_manager

    st.markdown(f"### Sonarr Instances for **{username}**")

    instances = token_mgr.list_instances(user_id)

    if instances:
        for inst in instances:
            iname = inst["instance_name"]
            active = (iname == current_instance() and st.session_state.get("current_sonarr_url"))
            label = f"{'✅ ' if active else ''}**{iname}** — {inst['sonarr_url']}"
            with st.expander(label, expanded=False):
                col1, col2, col3 = st.columns(3)
                with col1:
                    if not active:
                        if st.button("🔓 Activate", key=f"act_{iname}"):
                            load_user_token(iname)
                            st.session_state.pop("sidebar_delta", None)
                            st.rerun()
                with col2:
                    if st.button("🗑️ Delete", key=f"del_{iname}"):
                        token_mgr.delete_token(user_id, iname)
                        if iname == current_instance():
                            for k in ("current_sonarr_url", "current_api_key", "current_instance"):
                                st.session_state.pop(k, None)
                        st.rerun()
                with col3:
                    st.caption(f"Updated: {inst['updated_at'][:10]}")
    else:
        st.info("No instances configured yet.")

    st.markdown("---")
    st.markdown("### ➕ Add / Update Instance")

    new_name = st.text_input("Instance name", value="default",
                             help="e.g. 'default', '4K', 'Anime'")
    sonarr_url = st.text_input("Sonarr URL", placeholder="http://192.168.1.10:8989")
    api_key = st.text_input("API Key", type="password")

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("🔌 Test Connection"):
            if not sonarr_url or not api_key:
                st.error("Please enter URL and API key")
            else:
                with st.spinner("Testing..."):
                    ok, msg = test_sonarr_connection(sonarr_url, api_key)
                if ok:
                    st.success(f"✅ {msg}")
                else:
                    st.error(f"❌ {msg}")
    with c2:
        if st.button("💾 Save Instance", type="primary"):
            if not sonarr_url or not api_key or not new_name:
                st.error("Please fill in all fields")
            else:
                ok, msg = token_mgr.save_token(user_id, sonarr_url, api_key, new_name)
                if ok:
                    st.success(f"✅ {msg}")
                    load_user_token(new_name)
                    st.rerun()
                else:
                    st.error(f"Failed: {msg}")
    with c3:
        if st.button("✓ Use Without Saving"):
            if not sonarr_url or not api_key:
                st.error("Please enter URL and API key")
            else:
                st.session_state.current_sonarr_url = sonarr_url
                st.session_state.current_api_key = api_key
                st.session_state.current_instance = new_name or "default"
                st.success("✅ Configuration set for this session!")


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def show_analysis_page():
    st.title("📊 Current Analysis")
    user_id = st.session_state.user["id"]
    username = st.session_state.user["username"]
    role = st.session_state.user["role"]
    inst = current_instance()

    sonarr_url = st.session_state.get("current_sonarr_url", "")
    api_key = st.session_state.get("current_api_key", "")

    if not sonarr_url or not api_key:
        st.warning("⚠️ Please configure your Sonarr connection first")
        st.info("Go to **🔑 Configuration** in the sidebar to set up your Sonarr credentials")
        return

    if role == "readonly":
        st.info("ℹ️ You have read-only access. Contact your administrator to run new analyses.")
        if st.session_state.get("analysis_df") is None:
            db = st.session_state.history_db
            dates = db.get_analysis_dates(user_id, inst)
            if dates:
                df = db.load_analysis(user_id, dates[0], inst)
                summary = db.get_summary(user_id, dates[0], inst)
                if df is not None:
                    df = df.rename(columns={"series_title": "title"})
                    st.session_state["analysis_df"] = df
                    st.session_state["analysis_date"] = dates[0]
                    st.session_state["stats"] = {
                        "mean": summary["mean_avg_size_mb"] if summary else 0,
                        "std": summary["std_avg_size_mb"] if summary else 0,
                        "outlier_count": summary["outlier_count"] if summary else 0,
                        "outlier_percentage": summary["outlier_percentage"] if summary else 0,
                    }
        if st.session_state.get("analysis_df") is not None:
            analysis_date = st.session_state.get("analysis_date", "")
            st.caption(f"Showing latest saved analysis: {analysis_date[:16] if analysis_date else ''}")
            display_analysis_results()
        else:
            st.info("No analysis data available yet.")
        return

    with st.expander("🔧 Current Configuration"):
        st.write(f"**User:** {username}  |  **Instance:** `{inst}`")
        st.write(f"**Sonarr URL:** {sonarr_url}")
        st.write(f"**API Key:** {'*' * 20}{api_key[-4:]}")

    with st.expander("🔧 Advanced Options"):
        timeout = st.number_input("Request Timeout (s)", min_value=5, max_value=60, value=DEFAULT_TIMEOUT)
        z_threshold = st.number_input("Z-Score Threshold", min_value=1.0, max_value=5.0,
                                       value=DEFAULT_Z_THRESHOLD, step=0.5)
        absolute_threshold = st.number_input("Absolute Threshold (MB/ep)", min_value=0, max_value=10000, value=0)
        if absolute_threshold == 0:
            absolute_threshold = None
        save_to_history = st.checkbox("💾 Save to history", value=True)

    if st.button("🚀 Run Analysis", type="primary"):
        is_valid, sonarr_url, error, warning = validate_url(sonarr_url)
        if not is_valid:
            st.error(f"❌ Invalid URL: {error}")
            return
        if warning:
            st.warning(f"⚠️ {warning}")
        try:
            with st.spinner("🔄 Connecting to Sonarr..."):
                series_data, error = fetch_sonarr_data("api/v3/series", sonarr_url, api_key, timeout)
                if error:
                    st.error(error)
                    return
                if not series_data:
                    st.error("No series found in Sonarr")
                    return
                st.success(f"✅ Found {len(series_data)} series")
                series_df = pd.DataFrame([{
                    "series_id": s.get("id"), "title": s.get("title", "Unknown"),
                    "year": s.get("year", "N/A"), "status": s.get("status", "Unknown"),
                } for s in series_data])

            episodefile_df, failed_series, error = fetch_all_episode_files(
                series_data, sonarr_url, api_key, timeout
            )
            if error:
                st.error(error)
                return
            if failed_series:
                sample = ", ".join(failed_series[:5])
                extra = f" (+{len(failed_series)-5} more)" if len(failed_series) > 5 else ""
                st.warning(f"⚠️ Could not fetch files for {len(failed_series)} series: {sample}{extra}")

            st.success(f"✅ Found {len(episodefile_df)} episode files")

            with st.spinner("📊 Computing metrics..."):
                analysis_df = compute_metrics(series_df, episodefile_df)
                if len(analysis_df) == 0:
                    st.warning("No series with episode files found")
                    return
                analysis_df, stats = detect_outliers(analysis_df, z_threshold, absolute_threshold)

            if save_to_history:
                ok, msg = st.session_state.history_db.save_analysis(
                    user_id, analysis_df, stats, overwrite=True, instance_name=inst
                )
                if ok:
                    st.success(f"💾 {msg}")
                else:
                    st.warning(f"⚠️ {msg}")

            st.session_state["analysis_df"] = analysis_df
            st.session_state["episodefile_df"] = episodefile_df
            st.session_state["stats"] = stats
            st.session_state["analysis_date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            st.session_state.pop("sidebar_delta", None)
            st.success("✅ Analysis complete!")

        except Exception as e:
            st.error(f"❌ Unexpected error: {str(e)}")
            st.exception(e)

    if "analysis_df" in st.session_state and st.session_state["analysis_df"] is not None:
        display_analysis_results()


def display_analysis_results():
    analysis_df = st.session_state["analysis_df"]
    stats = st.session_state["stats"]
    episodefile_df: Optional[pd.DataFrame] = st.session_state.get("episodefile_df")

    st.markdown("---")
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("Total Series", len(analysis_df))
    with col2:
        st.metric("Total Episodes", f"{int(analysis_df['episode_count'].sum()):,}")
    with col3:
        st.metric("Total Storage", f"{analysis_df['total_size_gb'].sum():.2f} GB")
    with col4:
        st.metric("Avg Size/Episode", f"{stats.get('mean', 0):.2f} MB")
    with col5:
        st.metric("Outliers", stats.get("outlier_count", 0),
                  f"{stats.get('outlier_percentage', 0):.2f}%", delta_color="inverse")

    tab1, tab2, tab3, tab4 = st.tabs(["📋 Table", "📊 Charts", "🎬 Episode Breakdown", "🚨 Outliers"])

    # ------ TAB 1: Table ------
    with tab1:
        st.subheader("Series Analysis Table")
        has_quality = "primary_quality" in analysis_df.columns
        fcol1, fcol2, fcol3 = st.columns([3, 2, 1])
        with fcol1:
            search_term = st.text_input("🔍 Search title", placeholder="Type to filter...",
                                        key="tbl_search", label_visibility="collapsed")
        with fcol2:
            if has_quality:
                all_qualities = sorted(analysis_df["primary_quality"].unique().tolist())
                sel_qualities = st.multiselect("Quality", all_qualities, default=all_qualities, key="tbl_quality")
            else:
                sel_qualities = None
        with fcol3:
            only_outliers = st.checkbox("Outliers only", value=False, key="tbl_outliers")

        filtered = analysis_df.copy()
        if search_term:
            filtered = filtered[filtered["title"].str.contains(search_term, case=False, na=False)]
        if sel_qualities is not None:
            filtered = filtered[filtered["primary_quality"].isin(sel_qualities)]
        if only_outliers:
            filtered = filtered[filtered["is_outlier"]]

        base_cols = ["title", "episode_count", "total_size_gb", "avg_size_mb", "z_score", "is_outlier"]
        base_names = ["Series Title", "Episodes", "Total Size (GB)", "Avg Size (MB)", "Z-Score", "Outlier"]
        if has_quality:
            base_cols.insert(1, "primary_quality")
            base_names.insert(1, "Quality")

        display_df = filtered[base_cols].copy()
        display_df["total_size_gb"] = display_df["total_size_gb"].round(2)
        display_df["avg_size_mb"] = display_df["avg_size_mb"].round(2)
        display_df["z_score"] = display_df["z_score"].round(2)
        display_df.columns = base_names
        st.caption(f"Showing {len(display_df)} of {len(analysis_df)} series")
        st.dataframe(display_df.sort_values("Avg Size (MB)", ascending=False),
                     use_container_width=True, height=400)

    # ------ TAB 2: Charts ------
    with tab2:
        st.subheader("Top 20 Series by Average Size")
        top20 = analysis_df.nlargest(20, "avg_size_mb")
        colors = ["#e74c3c" if o else "#3498db" for o in top20["is_outlier"]]
        fig = go.Figure(go.Bar(
            y=top20["title"], x=top20["avg_size_mb"], orientation="h",
            marker=dict(color=colors), text=top20["avg_size_mb"].round(2), textposition="outside",
        ))
        fig.update_layout(xaxis_title="Average Size per Episode (MB)", height=600,
                          yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)

        if has_quality:
            st.subheader("Quality Breakdown")
            quality_stats = (
                analysis_df.groupby("primary_quality")
                .agg(series_count=("title", "count"), total_size_gb=("total_size_gb", "sum"))
                .reset_index().sort_values("total_size_gb", ascending=False)
            )
            qc1, qc2 = st.columns(2)
            with qc1:
                fig_pie = px.pie(quality_stats, names="primary_quality", values="series_count",
                                 title="Series count by quality",
                                 color_discrete_sequence=px.colors.qualitative.Set2)
                fig_pie.update_traces(textinfo="percent+label")
                st.plotly_chart(fig_pie, use_container_width=True)
            with qc2:
                fig_bar = px.bar(quality_stats, x="primary_quality", y="total_size_gb",
                                 title="Storage by quality (GB)", text=quality_stats["total_size_gb"].round(2),
                                 color="primary_quality", color_discrete_sequence=px.colors.qualitative.Set2)
                fig_bar.update_traces(textposition="outside")
                fig_bar.update_layout(showlegend=False, xaxis_title="", yaxis_title="GB")
                st.plotly_chart(fig_bar, use_container_width=True)

    # ------ TAB 3: Episode Breakdown ------
    with tab3:
        st.subheader("Episode-level Breakdown")
        if episodefile_df is None:
            st.info("Episode breakdown is only available for the current (live) analysis. Run a new analysis to see this data.")
        else:
            search_ep = st.text_input("Search series", key="ep_search")
            series_options = sorted(analysis_df["title"].tolist())
            if search_ep:
                series_options = [s for s in series_options if search_ep.lower() in s.lower()]

            if series_options:
                selected_series_title = st.selectbox("Select a series", series_options, key="ep_series")
                selected_row = analysis_df[analysis_df["title"] == selected_series_title]
                if len(selected_row) > 0:
                    series_id = int(selected_row.iloc[0]["series_id"])
                    eps = episodefile_df[episodefile_df["series_id"] == series_id].copy()
                    if len(eps) > 0:
                        eps["size_mb"] = (eps["size_bytes"] / (1024 ** 2)).round(2)
                        eps = eps.sort_values("size_mb", ascending=False)

                        avg_mb = eps["size_mb"].mean()
                        ec1, ec2, ec3 = st.columns(3)
                        with ec1:
                            st.metric("Episodes", len(eps))
                        with ec2:
                            st.metric("Avg Size", f"{avg_mb:.2f} MB")
                        with ec3:
                            st.metric("Total Size", f"{eps['size_mb'].sum()/1024:.2f} GB")

                        fig_ep = go.Figure(go.Bar(
                            x=eps["relative_path"].apply(lambda p: p.split("/")[-1] if p else "Unknown"),
                            y=eps["size_mb"],
                            marker_color=["#e74c3c" if s > avg_mb * 1.5 else "#3498db" for s in eps["size_mb"]],
                        ))
                        fig_ep.add_hline(y=avg_mb, line_dash="dash", line_color="orange",
                                         annotation_text=f"Avg: {avg_mb:.0f} MB")
                        fig_ep.update_layout(xaxis_title="Episode", yaxis_title="Size (MB)",
                                             height=400, xaxis_tickangle=-45)
                        st.plotly_chart(fig_ep, use_container_width=True)

                        disp_eps = eps[["relative_path", "season_number", "quality", "size_mb"]].copy()
                        disp_eps.columns = ["File", "Season", "Quality", "Size (MB)"]
                        st.dataframe(disp_eps, use_container_width=True, height=300)
                    else:
                        st.info("No episode files found for this series.")
            else:
                st.info("No series match your search.")

    # ------ TAB 4: Outliers ------
    with tab4:
        st.subheader("Outlier Series")
        outliers = analysis_df[analysis_df["is_outlier"]].copy()
        if len(outliers) > 0:
            mean_size = stats.get("mean", 1) or 1
            quality_means: Dict[str, float] = {}
            if "primary_quality" in analysis_df.columns:
                quality_means = analysis_df.groupby("primary_quality")["avg_size_mb"].mean().to_dict()

            def _savings(row: Any) -> float:
                baseline = quality_means.get(row.get("primary_quality", ""), mean_size)
                return max(0.0, (row["avg_size_mb"] - baseline) * row["episode_count"] / 1024)

            outliers["_savings_gb"] = outliers.apply(_savings, axis=1)
            outliers = outliers.sort_values("_savings_gb", ascending=False)
            total_savings = outliers["_savings_gb"].sum()
            st.warning(
                f"Found **{len(outliers)}** series with unusually large files  ·  "
                f"Potential saving if re-encoded: **{total_savings:.1f} GB**"
            )
            for _, row in outliers.iterrows():
                quality = row.get("primary_quality") if "primary_quality" in row.index else None
                q_mean = quality_means.get(quality, mean_size) if quality_means else mean_size
                times_library = row["avg_size_mb"] / mean_size
                times_quality = row["avg_size_mb"] / q_mean if q_mean > 0 else None
                savings = row["_savings_gb"]
                header = f"{row['title']}  ·  {row['avg_size_mb']:.0f} MB/ep" + (
                    f"  ·  💾 ~{savings:.1f} GB saving" if savings >= 0.1 else ""
                )
                with st.expander(header):
                    c1, c2 = st.columns(2)
                    with c1:
                        st.write(f"**Episodes:** {row['episode_count']}")
                        st.write(f"**Total size:** {row['total_size_gb']:.2f} GB")
                        if quality:
                            st.write(f"**Quality:** {quality}")
                    with c2:
                        st.write(f"**Avg size:** {row['avg_size_mb']:.0f} MB/ep")
                        st.write(f"**Z-Score:** {row['z_score']:.2f}")
                        st.write(f"**Library avg:** {mean_size:.0f} MB/ep")
                    lines = [f"- Uses **{times_library:.1f}×** the library average ({mean_size:.0f} MB/ep)"]
                    if quality and times_quality is not None:
                        lines.append(f"- Within **{quality}**, avg is {q_mean:.0f} MB/ep — this series is **{times_quality:.1f}×** that")
                        if times_quality < 1.2:
                            lines.append("- Size is close to expected for this quality — likely intentional")
                        elif savings >= 0.5:
                            lines.append(f"- Re-encoding to the {quality} average could free **~{savings:.1f} GB**")
                    st.markdown("\n".join(lines))
        else:
            st.success("✅ No outliers detected!")


# ---------------------------------------------------------------------------
# Historical Data
# ---------------------------------------------------------------------------

def show_history_page():
    st.title("📈 Historical Analysis")
    user_id = st.session_state.user["id"]
    inst = current_instance()
    db = st.session_state.history_db
    available_dates = db.get_analysis_dates(user_id, inst)

    if not available_dates:
        st.info("📭 No historical data yet. Run an analysis first!")
        return

    st.success(f"📊 Found {len(available_dates)} historical analyses  ·  Instance: `{inst}`")

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        ["📅 All Analyses", "🔄 Compare Dates", "📈 Trends", "📡 Codec Distribution", "🔮 Forecast"]
    )

    # ------ TAB 1: All Analyses ------
    with tab1:
        trends = db.get_global_trends(user_id, inst)
        if trends is not None and len(trends) > 0:
            disp = trends[["analysis_date", "total_series", "total_episodes",
                            "total_storage_gb", "mean_avg_size_mb", "outlier_count"]].copy()
            disp["total_storage_gb"] = disp["total_storage_gb"].round(2)
            disp["mean_avg_size_mb"] = disp["mean_avg_size_mb"].round(2)
            st.dataframe(disp, use_container_width=True)

            fig = go.Figure()
            fig.add_trace(go.Scatter(x=trends["analysis_date"], y=trends["total_storage_gb"].round(2),
                                     mode="lines+markers", name="Total Storage (GB)",
                                     line=dict(color="#3498db", width=3)))
            fig.update_layout(xaxis_title="Date", yaxis_title="Total Storage (GB)", height=400)
            st.plotly_chart(fig, use_container_width=True)

            fig2 = go.Figure()
            fig2.add_trace(go.Scatter(x=trends["analysis_date"], y=trends["mean_avg_size_mb"].round(2),
                                      mode="lines+markers", name="Mean Avg Size (MB)",
                                      line=dict(color="#2ecc71", width=3)))
            fig2.update_layout(xaxis_title="Date", yaxis_title="Mean Average Size (MB)", height=400)
            st.plotly_chart(fig2, use_container_width=True)

    # ------ TAB 2: Compare Dates ------
    with tab2:
        col1, col2 = st.columns(2)
        with col1:
            date1 = st.selectbox("First date (older)", options=available_dates,
                                 index=min(1, len(available_dates)-1) if len(available_dates) > 1 else 0,
                                 key="compare_date1")
        with col2:
            date2 = st.selectbox("Second date (newer)", options=available_dates, index=0, key="compare_date2")

        if st.button("🔄 Compare", type="primary"):
            if date1 == date2:
                st.warning("Please select two different dates")
            else:
                with st.spinner("Comparing..."):
                    comparison_df = db.compare_dates(user_id, date1, date2, inst)
                if comparison_df is None or len(comparison_df) == 0:
                    st.error("Failed to compare dates")
                else:
                    new_s = len(comparison_df[comparison_df["status"] == "new"])
                    removed_s = len(comparison_df[comparison_df["status"] == "removed"])
                    total_change = comparison_df["size_change_gb"].sum()
                    c1, c2, c3, c4 = st.columns(4)
                    with c1:
                        st.metric("New Series", new_s)
                    with c2:
                        st.metric("Removed Series", removed_s)
                    with c3:
                        st.metric("Storage Change", f"{abs(total_change):.2f} GB",
                                  delta=f"{total_change:+.2f} GB",
                                  delta_color="inverse" if total_change < 0 else "normal")
                    with c4:
                        avg_change = comparison_df[comparison_df["status"] == "existing"]["avg_size_change_mb"].mean()
                        st.metric("Avg Size Change", f"{abs(avg_change):.2f} MB",
                                  delta=f"{avg_change:+.2f} MB")

                    disp_comp = comparison_df.copy()
                    for col in ["size_change_gb", "size_change_pct", "avg_size_change_mb"]:
                        disp_comp[col] = disp_comp[col].round(2)
                    for col in ["episode_count_old", "episode_count_new"]:
                        disp_comp[col] = disp_comp[col].fillna(0).astype(int)
                    st.dataframe(disp_comp[["series_title", "status", "episodes_change",
                                            "size_change_gb", "size_change_pct", "avg_size_change_mb"]],
                                 use_container_width=True, height=400)

                    top_changes = comparison_df.nlargest(10, "size_change_gb")
                    colors = ["#28a745" if x < 0 else "#dc3545" for x in top_changes["size_change_gb"]]
                    fig = go.Figure(go.Bar(
                        y=top_changes["series_title"], x=top_changes["size_change_gb"].round(2),
                        orientation="h", marker=dict(color=colors),
                        text=top_changes["size_change_gb"].round(2), textposition="outside",
                    ))
                    fig.update_layout(xaxis_title="Size Change (GB)", height=500,
                                      yaxis={"categoryorder": "total ascending"})
                    st.plotly_chart(fig, use_container_width=True)

                    csv = comparison_df.to_csv(index=False).encode("utf-8")
                    st.download_button("📥 Download Comparison CSV", csv,
                                       f"comparison_{date1[:10]}_vs_{date2[:10]}.csv", "text/csv")

    # ------ TAB 3: Trends (per series) ------
    with tab3:
        conn = sqlite3.connect(db.db_path)
        series_list = pd.read_sql_query("""
            SELECT DISTINCT series_id, series_title FROM history
            WHERE user_id=? AND instance_name=? ORDER BY series_title
        """, conn, params=(user_id, inst))
        conn.close()

        if len(series_list) > 0:
            selected_series = st.selectbox(
                "Select series", options=series_list["series_id"].tolist(),
                format_func=lambda x: series_list[series_list["series_id"] == x]["series_title"].iloc[0],
            )
            if st.button("📊 Show Trend"):
                ts_size = db.get_time_series(user_id, selected_series, "total_size_gb", inst)
                ts_episodes = db.get_time_series(user_id, selected_series, "episode_count", inst)
                ts_avg = db.get_time_series(user_id, selected_series, "avg_size_mb", inst)
                if ts_size is not None and len(ts_size) > 0:
                    series_name = ts_size["series_title"].iloc[0]
                    st.subheader(f"Trend for: {series_name}")
                    fig = make_subplots(rows=3, cols=1,
                                        subplot_titles=("Total Size (GB)", "Episode Count", "Average Size (MB)"),
                                        vertical_spacing=0.1)
                    fig.add_trace(go.Scatter(x=ts_size["analysis_date"], y=ts_size["total_size_gb"].round(2),
                                             mode="lines+markers", name="Total Size"), row=1, col=1)
                    fig.add_trace(go.Scatter(x=ts_episodes["analysis_date"], y=ts_episodes["episode_count"],
                                             mode="lines+markers", name="Episodes"), row=2, col=1)
                    fig.add_trace(go.Scatter(x=ts_avg["analysis_date"], y=ts_avg["avg_size_mb"].round(2),
                                             mode="lines+markers", name="Avg Size"), row=3, col=1)
                    fig.update_layout(height=900, showlegend=False)
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.warning("No historical data for this series")
        else:
            st.info("No series data in history yet")

    # ------ TAB 4: Codec Distribution ------
    with tab4:
        st.subheader("Storage by Quality/Codec Over Time")
        codec_df = db.get_codec_trends(user_id, inst)
        if codec_df is not None and len(codec_df) > 0:
            latest_date = codec_df["analysis_date"].max()
            latest_codec = codec_df[codec_df["analysis_date"] == latest_date]

            cc1, cc2 = st.columns(2)
            with cc1:
                fig_pie = px.pie(latest_codec, names="primary_quality", values="total_size_gb",
                                 title=f"Storage by quality ({latest_date[:10]})",
                                 color_discrete_sequence=px.colors.qualitative.Set3)
                fig_pie.update_traces(textinfo="percent+label")
                st.plotly_chart(fig_pie, use_container_width=True)
            with cc2:
                fig_bar = px.bar(latest_codec, x="primary_quality", y="series_count",
                                 title="Series count by quality",
                                 color="primary_quality",
                                 color_discrete_sequence=px.colors.qualitative.Set3)
                fig_bar.update_layout(showlegend=False, xaxis_title="")
                st.plotly_chart(fig_bar, use_container_width=True)

            if len(codec_df["analysis_date"].unique()) > 1:
                st.subheader("Quality Evolution Over Time")
                fig_area = px.area(codec_df, x="analysis_date", y="total_size_gb",
                                   color="primary_quality", title="Storage (GB) by quality over time",
                                   color_discrete_sequence=px.colors.qualitative.Set3)
                st.plotly_chart(fig_area, use_container_width=True)
        else:
            st.info("No codec data available yet. Run an analysis to populate this view.")

    # ------ TAB 5: Forecast ------
    with tab5:
        st.subheader("🔮 Storage Forecast")
        trends_f = db.get_global_trends(user_id, inst)
        if trends_f is None or len(trends_f) < 3:
            st.info("At least 3 historical analyses are needed to generate a forecast.")
        else:
            trends_f = trends_f.sort_values("analysis_date")
            x = np.arange(len(trends_f))
            y = trends_f["total_storage_gb"].values

            coeffs = np.polyfit(x, y, deg=1)
            slope = coeffs[0]
            intercept = coeffs[1]

            forecast_steps = st.slider("Forecast periods (analyses)", min_value=1, max_value=12, value=6)
            x_future = np.arange(len(trends_f) + forecast_steps)
            y_pred = np.polyval(coeffs, x_future)

            # Estimate future dates assuming avg interval
            dates = pd.to_datetime(trends_f["analysis_date"])
            avg_interval = (dates.iloc[-1] - dates.iloc[0]) / max(len(dates) - 1, 1)
            future_dates = [dates.iloc[-1] + avg_interval * (i + 1) for i in range(forecast_steps)]
            all_dates = list(trends_f["analysis_date"]) + [d.strftime("%Y-%m-%d") for d in future_dates]

            fig_f = go.Figure()
            fig_f.add_trace(go.Scatter(
                x=trends_f["analysis_date"], y=y.round(2),
                mode="lines+markers", name="Historical", line=dict(color="#3498db", width=3)
            ))
            fig_f.add_trace(go.Scatter(
                x=all_dates[len(trends_f)-1:], y=y_pred[len(trends_f)-1:].round(2),
                mode="lines+markers", name="Forecast",
                line=dict(color="#e74c3c", width=2, dash="dash")
            ))
            fig_f.update_layout(xaxis_title="Date", yaxis_title="Total Storage (GB)", height=400)
            st.plotly_chart(fig_f, use_container_width=True)

            projected = y_pred[-1]
            growth = projected - y[-1]
            st.info(
                f"📈 **Trend:** {slope:+.2f} GB per analysis period  ·  "
                f"**Projected in {forecast_steps} periods:** {projected:.2f} GB  ·  "
                f"**Expected growth:** {growth:+.2f} GB"
            )

        # Manage data (admin only)
        st.markdown("---")
        st.subheader("⚙️ Manage Historical Data")
        if not is_admin():
            st.info("ℹ️ Only administrators can manage historical data")
        else:
            mc1, mc2 = st.columns(2)
            with mc1:
                st.markdown("#### Delete Specific Analysis")
                date_to_delete = st.selectbox("Select date to delete", options=available_dates, key="del_date")
                if st.button("🗑️ Delete Analysis", type="secondary"):
                    if st.session_state.get("confirm_delete", False):
                        ok, msg = db.delete_analysis(user_id, date_to_delete, inst)
                        if ok:
                            st.success(msg)
                        else:
                            st.error(msg)
                        st.session_state.confirm_delete = False
                        st.rerun()
                    else:
                        st.session_state.confirm_delete = True
                        st.warning("Click again to confirm deletion")
            with mc2:
                st.markdown("#### Cleanup Old Data")
                days_to_keep = st.number_input("Keep last N days", min_value=7, max_value=365, value=90)
                if st.button("🧹 Cleanup"):
                    ok, msg = db.cleanup_old_data(user_id, days_to_keep, inst)
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

            st.markdown("---")
            if st.button("📥 Export History to CSV"):
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                out = f"sonarr_history_{inst}_{ts}.csv"
                ok, msg = db.export_to_csv(user_id, out, inst)
                if ok:
                    with open(out, "rb") as f:
                        st.download_button("Download", f, out, "text/csv")


# ---------------------------------------------------------------------------
# User Management
# ---------------------------------------------------------------------------

def show_user_management_page():
    if not is_admin():
        st.error("⛔ Access Denied: Admin privileges required")
        return
    st.title("👥 User Management")
    user_mgr = st.session_state.user_manager

    st.markdown("### Create New User")
    col1, col2, col3 = st.columns(3)
    with col1:
        new_username = st.text_input("Username", key="new_user_username")
    with col2:
        new_password = st.text_input("Password", type="password", key="new_user_password")
    with col3:
        new_role = st.selectbox("Role", options=["readonly", "admin"], key="new_user_role")

    if st.button("Create User", type="primary"):
        if not new_username or not new_password:
            st.error("Please fill in all fields")
        else:
            ok, msg = user_mgr.create_user(new_username, new_password, new_role)
            if ok:
                st.success(msg)
            else:
                st.error(msg)
            if ok:
                st.rerun()

    st.markdown("---")
    st.markdown("### Existing Users")
    for user in user_mgr.list_users():
        with st.expander(f"👤 {user['username']} ({user['role']})"):
            c1, c2 = st.columns(2)
            with c1:
                st.write(f"**ID:** {user['id']}  |  **Role:** {user['role']}")
                st.write(f"**Created:** {user['created_at'][:10]}")
            with c2:
                last = user["last_login"]
                st.write(f"**Last Login:** {last[:16] if last else 'Never'}")
                st.write(f"**Active:** {'Yes' if user['is_active'] else 'No'}")
            if user["id"] != st.session_state.user["id"]:
                if st.button("🗑️ Delete User", key=f"del_user_{user['id']}"):
                    ok, msg = user_mgr.delete_user(user["id"])
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)
                    if ok:
                        st.rerun()
            else:
                st.info("You cannot delete your own account")


# ---------------------------------------------------------------------------
# Scheduler (admin only)
# ---------------------------------------------------------------------------

def show_scheduler_page():
    if not is_admin():
        st.error("⛔ Access Denied: Admin privileges required")
        return
    st.title("⏰ Scheduled Analysis")
    st.markdown("Scheduled analyses run automatically when the app is opened and the scheduled time has passed.")

    user_id = st.session_state.user["id"]
    db = st.session_state.history_db
    token_mgr = st.session_state.token_manager

    schedules = db.list_schedules(user_id)
    if schedules:
        st.subheader("Active Schedules")
        for sched in schedules:
            iname = sched["instance_name"]
            freq = sched["frequency_hours"]
            last = sched.get("last_run") or "Never"
            next_r = sched.get("next_run") or "—"
            enabled = bool(sched.get("enabled", 1))
            with st.expander(f"{'🟢' if enabled else '🔴'} **{iname}** — every {freq}h"):
                st.write(f"**Last run:** {str(last)[:16]}  |  **Next run:** {str(next_r)[:16]}")
                dc1, dc2 = st.columns(2)
                with dc1:
                    if st.button("🗑️ Delete Schedule", key=f"del_sched_{iname}"):
                        db.delete_schedule(user_id, iname)
                        st.rerun()
                with dc2:
                    if st.button("▶️ Run Now", key=f"run_now_{iname}"):
                        with st.spinner(f"Running analysis for {iname}..."):
                            ok_t, creds, _ = token_mgr.load_token(user_id, iname)
                            if ok_t:
                                series_data, err = fetch_sonarr_data(
                                    "api/v3/series", creds["sonarr_url"], creds["api_token"], DEFAULT_TIMEOUT
                                )
                                if not err and series_data:
                                    series_df = pd.DataFrame([{
                                        "series_id": s.get("id"), "title": s.get("title", "Unknown"),
                                        "year": s.get("year", "N/A"), "status": s.get("status", "Unknown"),
                                    } for s in series_data])
                                    all_f: List[Dict] = []
                                    for s in series_data:
                                        sid = s.get("id")
                                        if sid is None:
                                            continue
                                        eps, e2 = fetch_sonarr_data(
                                            "api/v3/episodefile", creds["sonarr_url"],
                                            creds["api_token"], DEFAULT_TIMEOUT, {"seriesId": sid}
                                        )
                                        if e2 or not eps:
                                            continue
                                        for ef in eps:
                                            all_f.append({
                                                "episode_file_id": ef.get("id"),
                                                "series_id": ef.get("seriesId"),
                                                "size_bytes": ef.get("size", 0),
                                                "quality": ef.get("quality", {}).get("quality", {}).get("name", "Unknown"),
                                                "relative_path": ef.get("relativePath", ""),
                                                "season_number": ef.get("seasonNumber", 0),
                                            })
                                    if all_f:
                                        edf = pd.DataFrame(all_f)
                                        adf = compute_metrics(series_df, edf)
                                        adf, sts = detect_outliers(adf)
                                        db.save_analysis(user_id, adf, sts, overwrite=True, instance_name=iname)
                                        db.update_schedule_last_run(user_id, iname)
                                        st.success(f"✅ Analysis complete for '{iname}'")
                                        st.rerun()
                                    else:
                                        st.error("No episode files found")
                                else:
                                    st.error(f"Could not connect: {err}")
                            else:
                                st.error(f"No credentials for instance '{iname}'")
    else:
        st.info("No schedules configured yet.")

    st.markdown("---")
    st.subheader("➕ Create New Schedule")
    instances = token_mgr.list_instances(user_id)
    if not instances:
        st.warning("No instances configured. Add a Sonarr instance in **🔑 Configuration** first.")
    else:
        inst_names = [i["instance_name"] for i in instances]
        sched_instance = st.selectbox("Instance", inst_names, key="sched_inst")
        freq_hours = st.selectbox("Run every", [6, 12, 24, 48, 72, 168], index=2,
                                  format_func=lambda h: f"{h}h" if h < 24 else f"{h//24}d",
                                  key="sched_freq")
        if st.button("💾 Save Schedule", type="primary"):
            ok, msg = db.save_schedule(user_id, sched_instance, freq_hours)
            if ok:
                st.success(msg)
            else:
                st.error(msg)
            if ok:
                st.rerun()


# ===========================================================================
# MAIN
# ===========================================================================

def main():
    user_mgr = st.session_state.user_manager

    if not user_mgr.has_admin():
        show_first_run_page()
        return

    if not is_logged_in():
        show_login_page()
        return

    # Passive scheduler check
    run_scheduled_analyses()

    user = st.session_state.user
    inst = current_instance()

    with st.sidebar:
        st.title("📊 Sonarr Analyzer")
        st.markdown("### v0.4")
        st.markdown("---")
        st.markdown(f"**User:** {user['username']}")
        st.markdown(f"**Role:** {user['role'].upper()}")
        if inst != "default":
            st.markdown(f"**Instance:** `{inst}`")
        st.markdown("---")

        pages = ["🏠 Dashboard", "🔍 Analysis", "📈 Historical Data", "🔑 Configuration", "👤 My Profile"]
        if is_admin():
            pages += ["👥 User Management", "⏰ Scheduler"]

        page = st.radio("Navigation", options=pages, label_visibility="collapsed")
        st.markdown("---")

        # Sidebar quick stats
        if st.session_state.get("analysis_df") is not None:
            df = st.session_state["analysis_df"]
            st.markdown("### Last Analysis")
            st.metric("Series", len(df))
            st.metric("Storage", f"{df['total_size_gb'].sum():.2f} GB")

        db = st.session_state.history_db
        dates = db.get_analysis_dates(user["id"], inst)
        if dates:
            st.markdown("---")
            st.markdown("### Historical Data")
            st.metric("Analyses Saved", len(dates))
            st.caption(f"Latest: {dates[0][:10]}")

            if len(dates) >= 2 and "sidebar_delta" not in st.session_state:
                comparison = db.compare_dates(user["id"], dates[1], dates[0], inst)
                if comparison is not None:
                    st.session_state["sidebar_delta"] = {
                        "new": int(len(comparison[comparison["status"] == "new"])),
                        "removed": int(len(comparison[comparison["status"] == "removed"])),
                        "storage_change": float(comparison["size_change_gb"].sum()),
                        "date_from": dates[1][:10],
                        "date_to": dates[0][:10],
                    }

            if "sidebar_delta" in st.session_state:
                delta = st.session_state["sidebar_delta"]
                st.markdown("**Since previous:**")
                st.caption(f"🆕 {delta['new']} new  ·  🗑️ {delta['removed']} removed")
                change = delta["storage_change"]
                icon = "🔴" if change > 0 else "🟢"
                st.caption(f"{icon} {change:+.1f} GB  ({delta['date_from']} → {delta['date_to']})")

        st.markdown("---")
        if st.button("🚪 Logout", type="secondary"):
            logout()

    if "Dashboard" in page:
        show_dashboard_page()
    elif "Analysis" in page:
        show_analysis_page()
    elif "Historical" in page:
        show_history_page()
    elif "Configuration" in page:
        show_token_config_page()
    elif "Profile" in page:
        show_profile_page()
    elif "User Management" in page:
        show_user_management_page()
    elif "Scheduler" in page:
        show_scheduler_page()


if __name__ == "__main__":
    main()
