"""
Runtime configuration read from environment variables.
"""

import os
from pathlib import Path
from typing import List

# The mobile API's port (uvicorn in docker-entrypoint.sh, EXPOSE in the Dockerfile)
API_PORT = 8502


def data_dir() -> Path:
    return Path(os.environ.get("SONARR_ANALYZER_DATA_DIR", "data"))


def users_db_path() -> str:
    return str(data_dir() / "users.db")


def tokens_db_path() -> str:
    return str(data_dir() / "tokens.db")


def master_key_path() -> str:
    return str(data_dir() / ".master.key")


def history_db_path() -> str:
    return str(data_dir() / "sonarr_history.db")


def scheduler_poll_seconds() -> int:
    return int(os.environ.get("SONARR_ANALYZER_SCHEDULER_POLL", "60"))


def in_app_scheduler_enabled() -> bool:
    """False when a dedicated scheduler process runs instead (the Docker image does this),
    and in the demo, which never analyses."""
    return os.environ.get("SONARR_ANALYZER_SCHEDULER", "1") != "0" and not demo_enabled()


def allowed_sonarr_hosts() -> List[str]:
    """
    Optional allow-list of Sonarr hosts ("host" or "host:port"), comma-separated in
    SONARR_ANALYZER_ALLOWED_HOSTS. Empty means any host is allowed.
    """
    raw = os.environ.get("SONARR_ANALYZER_ALLOWED_HOSTS", "")
    return [h.strip().lower() for h in raw.split(",") if h.strip()]


TLS_MODES = ("none", "self-signed")


def tls_mode() -> str:
    """
    SONARR_ANALYZER_TLS: "none" (default, plain HTTP, e.g. behind a reverse proxy) or
    "self-signed" (generate a certificate in the data directory and serve HTTPS).
    """
    mode = os.environ.get("SONARR_ANALYZER_TLS", "none").strip().lower() or "none"
    if mode not in TLS_MODES:
        raise ValueError(f"SONARR_ANALYZER_TLS must be one of {', '.join(TLS_MODES)}, not {mode!r}")
    return mode


def tls_hostnames() -> List[str]:
    """Extra names or IPs for the self-signed certificate (SONARR_ANALYZER_TLS_HOSTNAMES)."""
    raw = os.environ.get("SONARR_ANALYZER_TLS_HOSTNAMES", "")
    return [h.strip() for h in raw.split(",") if h.strip()]


def api_enabled() -> bool:
    """False when SONARR_ANALYZER_API=0, or in the demo: the container then runs no mobile API."""
    return os.environ.get("SONARR_ANALYZER_API", "1") != "0" and not demo_enabled()


def demo_enabled() -> bool:
    """SONARR_ANALYZER_DEMO=1: the public, read-only demo with made-up data (never at home)."""
    return os.environ.get("SONARR_ANALYZER_DEMO", "0") == "1"


def public_url() -> str:
    """The API address the phones use (SONARR_ANALYZER_PUBLIC_URL), e.g. behind a proxy."""
    return os.environ.get("SONARR_ANALYZER_PUBLIC_URL", "").strip().rstrip("/")
