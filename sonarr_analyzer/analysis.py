"""
Library analysis: fetch series and episode files from Sonarr, compute per-series
storage metrics and flag outliers. Free of Streamlit so it runs in the UI, the
background scheduler and tests alike.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd

from sonarr_analyzer.media import (
    EFFICIENT_CODECS,
    DiskUsage,
    library_disk_usage,
    normalize_codec,
    parse_runtime_minutes,
)
from sonarr_analyzer.sonarr_client import SonarrClient, SonarrError

logger = logging.getLogger(__name__)

DEFAULT_Z_THRESHOLD = 2.0
# Measured on a 660-series / 23k-file library: 1 worker 91s, 4 workers 24s, 8 workers 13s
DEFAULT_WORKERS = 8

MODE_FULL = "full"
MODE_FAST = "fast"

METRIC_PER_EPISODE = "avg_size_mb"
METRIC_PER_MINUTE = "mb_per_min"
METRIC_LABELS = {METRIC_PER_EPISODE: "MB per episode", METRIC_PER_MINUTE: "MB per minute"}
METRIC_UNITS = {METRIC_PER_EPISODE: "MB/ep", METRIC_PER_MINUTE: "MB/min"}
# Use MB/minute only when most series report runtimes; otherwise MB/episode
MIN_RUNTIME_COVERAGE = 0.5
# Fewer peers than this and a quantile is too noisy to use as a re-encode target
MIN_PEERS = 3
# Re-encode estimates: conservative reference size and maximum assumed reduction
REENCODE_TARGET_QUANTILE = 0.75
MAX_REENCODE_REDUCTION = 0.5
# A series counts as a re-encode candidate when it would free at least this much
MIN_CANDIDATE_SAVING_GB = 1.0

# progress_cb(done, total, series_title)
ProgressCallback = Callable[[int, int, str], None]


@dataclass
class AnalysisResult:
    analysis_df: pd.DataFrame
    episodefile_df: pd.DataFrame
    stats: Dict
    total_series: int
    failed_series: List[str] = field(default_factory=list)
    mode: str = MODE_FULL
    disk: Optional[DiskUsage] = None
    # Re-encode candidates (estimate_savings >= MIN_CANDIDATE_SAVING_GB)
    recoverable_gb: float = 0.0
    candidate_count: int = 0
    duration_s: Optional[float] = None


EPISODE_FILE_COLUMNS = [
    "episode_file_id",
    "series_id",
    "size_bytes",
    "quality",
    "quality_resolution",
    "video_codec",
    "runtime_minutes",
    "relative_path",
    "season_number",
]


def series_to_df(series_data: List[Dict]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "series_id": s.get("id"),
                "title": s.get("title", "Unknown"),
                "year": s.get("year", "N/A"),
                "status": s.get("status", "Unknown"),
            }
            for s in series_data
        ],
        columns=["series_id", "title", "year", "status"],
    )


def episode_file_record(ef: Dict) -> Dict:
    quality = (ef.get("quality") or {}).get("quality") or {}
    media_info = ef.get("mediaInfo") or {}
    return {
        "episode_file_id": ef.get("id"),
        "series_id": ef.get("seriesId"),
        "size_bytes": ef.get("size", 0),
        "quality": quality.get("name", "Unknown"),
        "quality_resolution": quality.get("resolution") or 0,
        "video_codec": normalize_codec(media_info.get("videoCodec")),
        "runtime_minutes": parse_runtime_minutes(media_info.get("runTime")),
        "relative_path": ef.get("relativePath", ""),
        "season_number": ef.get("seasonNumber", 0),
    }


def _primary(files: pd.DataFrame, col: str, default) -> pd.Series:
    """
    Each series' most common value of `col`, ignoring missing and `default` ("unknown")
    values; ties go to the smallest value, like Series.mode(). One count for the whole
    library (a per-series lambda took most of an analysis's time).
    """
    known = files.loc[files[col].notna() & (files[col] != default), ["series_id", col]]
    counts = known.groupby(["series_id", col]).size().rename("n").reset_index()
    counts = counts.sort_values(["series_id", "n", col], ascending=[True, False, True])
    return counts.drop_duplicates("series_id").set_index("series_id")[col]


def compute_metrics(series_df: pd.DataFrame, episodefile_df: pd.DataFrame) -> pd.DataFrame:
    files = episodefile_df.copy()
    for col, default in (("quality_resolution", 0), ("video_codec", "Unknown")):
        if col not in files:
            files[col] = default
    if "runtime_minutes" not in files:
        files["runtime_minutes"] = float("nan")
    files["runtime_minutes"] = pd.to_numeric(files["runtime_minutes"], errors="coerce")
    # MB/minute only counts files that report a runtime
    files["bytes_with_runtime"] = files["size_bytes"].where(files["runtime_minutes"].notna(), 0)

    grouped = files.groupby("series_id")
    series_stats = grouped.agg(
        episode_count=("episode_file_id", "count"),
        total_size_bytes=("size_bytes", "sum"),
        total_minutes=("runtime_minutes", "sum"),
        bytes_with_runtime=("bytes_with_runtime", "sum"),
    ).reset_index()
    series_stats["total_size_gb"] = series_stats["total_size_bytes"] / (1024**3)
    series_stats["avg_size_mb"] = (
        series_stats["total_size_bytes"] / series_stats["episode_count"]
    ) / (1024**2)
    minutes = series_stats["total_minutes"].where(series_stats["total_minutes"] > 0)
    series_stats["total_minutes"] = minutes
    series_stats["mb_per_min"] = series_stats["bytes_with_runtime"] / (1024**2) / minutes

    modes = (
        pd.DataFrame(
            {
                "primary_quality": _primary(files, "quality", "Unknown"),
                "primary_codec": _primary(files, "video_codec", "Unknown"),
                "primary_resolution": _primary(files, "quality_resolution", 0),
            }
        )
        .rename_axis("series_id")
        .reset_index()
    )
    series_stats = series_stats.merge(modes, on="series_id", how="left")
    series_stats = series_stats.drop(columns=["bytes_with_runtime"])

    analysis_df = series_df.merge(series_stats, on="series_id", how="left")
    analysis_df["episode_count"] = analysis_df["episode_count"].fillna(0).astype(int)
    analysis_df["total_size_gb"] = analysis_df["total_size_gb"].fillna(0)
    analysis_df["avg_size_mb"] = analysis_df["avg_size_mb"].fillna(0)
    analysis_df["primary_quality"] = analysis_df["primary_quality"].fillna("Unknown")
    analysis_df["primary_codec"] = analysis_df["primary_codec"].fillna("Unknown")
    analysis_df["primary_resolution"] = analysis_df["primary_resolution"].fillna(0).astype(int)
    return analysis_df[analysis_df["episode_count"] > 0].copy()


def metrics_from_statistics(series_data: List[Dict]) -> pd.DataFrame:
    """
    Fast mode: per-series totals from /series statistics (one request for the whole
    library). Matches the per-file sums exactly, but has no quality, codec or runtime.
    """
    rows = []
    for s in series_data:
        stats = s.get("statistics") or {}
        count = int(stats.get("episodeFileCount") or 0)
        size = int(stats.get("sizeOnDisk") or 0)
        if s.get("id") is None or count == 0:
            continue
        rows.append(
            {
                "series_id": s["id"],
                "title": s.get("title", "Unknown"),
                "year": s.get("year", "N/A"),
                "status": s.get("status", "Unknown"),
                "episode_count": count,
                "total_size_bytes": size,
                "total_size_gb": size / 1024**3,
                "avg_size_mb": size / count / 1024**2,
                "total_minutes": float("nan"),
                "mb_per_min": float("nan"),
                "primary_quality": "Unknown",
                "primary_codec": "Unknown",
                "primary_resolution": 0,
            }
        )
    return pd.DataFrame(rows)


def choose_metric(df: pd.DataFrame) -> str:
    """MB/minute when most series report runtimes (fairer to long episodes), else MB/episode."""
    if METRIC_PER_MINUTE in df and len(df):
        if df[METRIC_PER_MINUTE].notna().mean() >= MIN_RUNTIME_COVERAGE:
            return METRIC_PER_MINUTE
    return METRIC_PER_EPISODE


def detect_outliers(
    df: pd.DataFrame,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
    absolute_threshold: Optional[float] = None,
    metric: str = METRIC_PER_EPISODE,
) -> Tuple[pd.DataFrame, Dict]:
    """
    Flag series whose `metric` is more than `z_threshold` standard deviations above the
    mean (or above `absolute_threshold`, in the metric's unit). Series without a value
    for the metric are never flagged.
    """
    if len(df) == 0:
        return df, {}
    df = df.copy()
    values = pd.to_numeric(df[metric], errors="coerce")
    mean_value = float(values.mean())
    std_value = values.std()
    # A single series has no spread: std() is NaN
    std_value = 0.0 if pd.isna(std_value) else float(std_value)
    df["z_score"] = ((values - mean_value) / std_value).fillna(0.0) if std_value > 0 else 0.0
    threshold = mean_value + z_threshold * std_value
    df["is_outlier"] = (values > threshold).fillna(False) if std_value > 0 else False
    if absolute_threshold is not None:
        df["is_outlier"] = df["is_outlier"] | (values > absolute_threshold).fillna(False)
    df["is_outlier"] = df["is_outlier"].astype(bool)
    outlier_count = int(df["is_outlier"].sum())
    stats = {
        "metric": metric,
        "mean": mean_value,
        "std": std_value,
        "z_threshold": threshold,
        "outlier_count": outlier_count,
        "outlier_percentage": outlier_count / len(df) * 100,
    }
    return df, stats


def estimate_savings(df: pd.DataFrame) -> pd.DataFrame:
    """
    Estimate what re-encoding each series from an older codec (H.264, XviD, ...) to
    HEVC could free, using the library itself as the reference.

    The re-encoded size is assumed to be the larger of:
      * the upper quartile (p75) MB/minute of the library's HEVC/AV1 series at the
        same resolution (all resolutions if there are too few peers), and
      * half the current size: HEVC rarely saves more than ~50% at similar quality.
    Series already in HEVC/AV1 get no saving (shrinking them means lowering quality),
    and estimates need per-minute data, i.e. a full analysis.

    Returns a frame indexed like `df` with `target_mb_per_min`, `potential_savings_gb`
    and `target_basis` (a short description of the reference used).
    """
    out = pd.DataFrame(index=df.index)
    out["target_mb_per_min"] = float("nan")
    out["potential_savings_gb"] = 0.0
    out["target_basis"] = ""
    if len(df) == 0:
        return out
    if choose_metric(df) != METRIC_PER_MINUTE or "primary_codec" not in df:
        out["target_basis"] = "needs codec and runtime data (run a full analysis)"
        return out

    rated = df[df[METRIC_PER_MINUTE].notna()]
    efficient = rated[rated["primary_codec"].isin(EFFICIENT_CODECS)]
    by_res = efficient.groupby("primary_resolution")[METRIC_PER_MINUTE]
    peers_by_res = by_res.quantile(REENCODE_TARGET_QUANTILE)[by_res.count() >= MIN_PEERS].to_dict()
    overall_peer = (
        float(efficient[METRIC_PER_MINUTE].quantile(REENCODE_TARGET_QUANTILE))
        if len(efficient) >= MIN_PEERS
        else None
    )

    convertible = (df["primary_codec"] != "Unknown") & ~df["primary_codec"].isin(EFFICIENT_CODECS)
    for idx, row in df.iterrows():
        current = row[METRIC_PER_MINUTE]
        if pd.isna(current):
            out.at[idx, "target_basis"] = "no runtime information"
            continue
        if not convertible[idx]:
            out.at[idx, "target_basis"] = (
                f"already {row['primary_codec']}"
                if row["primary_codec"] != "Unknown"
                else "unknown codec"
            )
            continue
        res = row["primary_resolution"]
        if res in peers_by_res:
            peer, peer_label = peers_by_res[res], f"HEVC/AV1 series at {res}p"
        elif overall_peer is not None:
            peer, peer_label = overall_peer, "all HEVC/AV1 series"
        else:
            peer, peer_label = None, None
        half = current * (1 - MAX_REENCODE_REDUCTION)
        if peer is not None and peer >= half:
            target, basis = peer, f"upper quartile of {peer_label}"
        else:
            target, basis = half, "half the current size (HEVC rarely saves more)"
        out.at[idx, "target_mb_per_min"] = target
        out.at[idx, "target_basis"] = basis
        saving = (current - target) * row["total_minutes"] / 1024
        out.at[idx, "potential_savings_gb"] = max(0.0, saving) if pd.notna(saving) else 0.0
    return out


def fetch_episode_files(
    client: SonarrClient,
    series_data: List[Dict],
    max_workers: int = DEFAULT_WORKERS,
    progress_cb: Optional[ProgressCallback] = None,
) -> Tuple[List[Dict], List[str]]:
    """
    Fetch episode files for every series concurrently.

    Returns (episode file records, titles of series that failed). `progress_cb` is
    invoked from the calling thread, so it may safely touch Streamlit widgets.
    """
    records: List[Dict] = []
    failed: List[str] = []
    valid = []
    for s in series_data:
        if s.get("id") is None:
            failed.append(s.get("title", "Unknown"))
        else:
            valid.append(s)

    total = len(series_data)
    done = len(failed)
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        futures = {pool.submit(client.get_episode_files, s["id"]): s for s in valid}
        for future in as_completed(futures):
            series = futures[future]
            title = series.get("title", "Unknown")
            try:
                records.extend(episode_file_record(ef) for ef in future.result())
            except SonarrError as e:
                logger.warning("Could not fetch episode files for %s: %s", title, e)
                failed.append(title)
            done += 1
            if progress_cb:
                progress_cb(done, total, title)
    return records, failed


def fetch_disk_usage(client: SonarrClient) -> Optional[DiskUsage]:
    """Disk usage of the library's root folders, or None if Sonarr doesn't provide it."""
    try:
        return library_disk_usage(client.get_disk_space(), client.get_root_folders())
    except Exception as e:  # optional data: never fail an analysis over it
        logger.warning("Could not read disk space from Sonarr: %s", e)
        return None


def run_analysis(
    client: SonarrClient,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
    absolute_threshold: Optional[float] = None,
    max_workers: int = DEFAULT_WORKERS,
    progress_cb: Optional[ProgressCallback] = None,
    mode: str = MODE_FULL,
    metric: Optional[str] = None,
) -> AnalysisResult:
    """
    Run a library analysis.

    mode="full" fetches every episode file (quality, codec, runtime, per-episode detail);
    mode="fast" uses only the series list (one request: totals and MB/episode).
    `metric` defaults to MB/minute when runtimes are available, else MB/episode.

    Raises SonarrError when Sonarr cannot be reached or the library has nothing to analyse.
    """
    started = time.perf_counter()
    series_data = client.get_series()
    if not series_data:
        raise SonarrError("No series found in Sonarr")

    if mode == MODE_FAST:
        analysis_df = metrics_from_statistics(series_data)
        episodefile_df = pd.DataFrame(columns=EPISODE_FILE_COLUMNS)
        failed: List[str] = []
    else:
        records, failed = fetch_episode_files(client, series_data, max_workers, progress_cb)
        if not records:
            raise SonarrError("No episode files found in any series")
        episodefile_df = pd.DataFrame(records, columns=EPISODE_FILE_COLUMNS)
        # All-None runtimes would otherwise give an object column
        episodefile_df["runtime_minutes"] = pd.to_numeric(
            episodefile_df["runtime_minutes"], errors="coerce"
        )
        analysis_df = compute_metrics(series_to_df(series_data), episodefile_df)

    if len(analysis_df) == 0:
        raise SonarrError("No series with episode files found")
    metric = metric or choose_metric(analysis_df)
    if metric == METRIC_PER_MINUTE and mode == MODE_FAST:
        metric = METRIC_PER_EPISODE
    analysis_df, stats = detect_outliers(analysis_df, z_threshold, absolute_threshold, metric)

    # Per-series estimates travel with the result (and into history)
    analysis_df = analysis_df.join(estimate_savings(analysis_df))
    savings = analysis_df["potential_savings_gb"]
    candidates = savings[savings >= MIN_CANDIDATE_SAVING_GB]
    disk = fetch_disk_usage(client)

    return AnalysisResult(
        analysis_df=analysis_df,
        episodefile_df=episodefile_df,
        stats=stats,
        total_series=len(series_data),
        failed_series=sorted(failed),
        mode=mode,
        disk=disk,
        recoverable_gb=float(candidates.sum()),
        candidate_count=int(len(candidates)),
        duration_s=time.perf_counter() - started,
    )
