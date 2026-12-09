"""
Read-only JSON API for the mobile apps (https://sonarr-analyzer.dev/docs/api/), served by uvicorn on
its own port next to the Streamlit app. Run with: uvicorn sonarr_analyzer.api:app
"""

import logging
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any, Deque, Dict, List, Optional

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

import sonarr_analyzer
from sonarr_analyzer import config, dashboard
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.overview import Overview, load_overview
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import HistoryDatabase, _num

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

API_VERSION = 1
MAX_FAILURES = 10
FAILURE_WINDOW_S = 10 * 60
# Past this many IPs, forget those whose last failure is outside the window
MAX_TRACKED_IPS = 10_000
TOP_ROWS = 5  # as many as the web Dashboard shows
PROJECTION_DAYS_WITHOUT_RUNWAY = 182
INSTANCE_STATUS = {"connected": "ok", "unreachable": "error"}

app = FastAPI(
    title="Sonarr Analyzer API",
    version=sonarr_analyzer.__version__,
    openapi_url="/api/v1/openapi.json",
    docs_url=None,
    redoc_url=None,
)


@app.middleware("http")
async def no_api_in_demo(request: Request, call_next):
    """The public demo has no API (no tokens, no pairing), even if uvicorn is started by hand."""
    if config.demo_enabled():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Responses carry tokens and private data: never sniffed, framed or cached."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@lru_cache(maxsize=1)
def get_user_manager() -> UserManager:
    return UserManager(config.users_db_path())


@lru_cache(maxsize=1)
def get_token_manager() -> TokenManager:
    return TokenManager(config.tokens_db_path(), config.master_key_path())


@lru_cache(maxsize=1)
def get_history_db() -> HistoryDatabase:
    return HistoryDatabase(config.history_db_path())


class FailureLimiter:
    """
    Failed sign-in attempts per client IP in a sliding window. Kept in memory.
    shortcut: per process, so uvicorn must run one worker; use a shared store to scale out
    """

    def __init__(
        self,
        max_failures: int = MAX_FAILURES,
        window_s: float = FAILURE_WINDOW_S,
        max_tracked_ips: int = MAX_TRACKED_IPS,
    ):
        self.max_failures = max_failures
        self.window_s = window_s
        self.max_tracked_ips = max_tracked_ips
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _recent(self, ip: str, now: float) -> Deque[float]:
        failures = self._failures[ip]
        while failures and now - failures[0] > self.window_s:
            failures.popleft()
        return failures

    def blocked(self, ip: str) -> bool:
        with self._lock:
            now = time.monotonic()
            blocked = len(self._recent(ip, now)) >= self.max_failures
            if not self._failures[ip]:
                del self._failures[ip]
            return blocked

    def record_failure(self, ip: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._recent(ip, now).append(now)
            if len(self._failures) > self.max_tracked_ips:
                # IPs that failed once and never came back (e.g. rotating IPv6 addresses)
                stale = [i for i, f in self._failures.items() if now - f[-1] > self.window_s]
                for i in stale:
                    del self._failures[i]


login_limiter = FailureLimiter()
Users = Annotated[UserManager, Depends(get_user_manager)]
Tokens = Annotated[TokenManager, Depends(get_token_manager)]
History = Annotated[HistoryDatabase, Depends(get_history_db)]
Credentials = Annotated[
    Optional[HTTPAuthorizationCredentials], Depends(HTTPBearer(auto_error=False))
]


def _client_ip(request: Request) -> str:
    # With --proxy-headers, uvicorn already put the forwarded address here for trusted proxies
    return request.client.host if request.client else "unknown"


def current_user(
    credentials: Credentials,
    users: Users,
) -> Dict:
    """The user behind `Authorization: Bearer <token>`; 401 otherwise (never a query string)."""
    user = users.user_for_token(credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(
            status_code=401, detail="Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


CurrentUser = Annotated[Dict, Depends(current_user)]


class LoginRequest(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)
    device_name: str = Field(default="", max_length=200)


@app.get("/api/v1/health")
def health() -> Dict:
    """Server and API version, so a client can tell whether it is compatible."""
    return {
        "server_version": sonarr_analyzer.__version__,
        "api_version": API_VERSION,
        "tls": config.tls_mode(),
    }


@app.post("/api/v1/auth/token", status_code=201)
def login(body: LoginRequest, request: Request, users: Users) -> Dict:
    """Sign in with username and password; returns a token for this device."""
    ip = _client_ip(request)
    if login_limiter.blocked(ip):
        logger.warning("API sign-in from %s rate limited", ip)
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later")

    ok, user, message = users.authenticate(body.username, body.password)
    token = users.create_api_token(user["id"], body.device_name) if ok else None
    if token is None:
        login_limiter.record_failure(ip)
        logger.info("API sign-in failed for %r from %s", body.username, ip)
        raise HTTPException(status_code=401, detail=message if not ok else "Sign-in failed")

    logger.info("API sign-in for %r from %s", user["username"], ip)
    return {"token": token, "user": {"id": user["id"], "username": user["username"]}}


class PairRequest(BaseModel):
    code: str = Field(max_length=200)
    device_name: str = Field(default="", max_length=200)


@app.post("/api/v1/auth/pair", status_code=201)
def pair(body: PairRequest, request: Request, users: Users) -> Dict:
    """Sign in with the one-time code from the QR in My profile."""
    ip = _client_ip(request)
    if login_limiter.blocked(ip):
        logger.warning("API pairing from %s rate limited", ip)
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later")

    paired = users.redeem_pairing_code(body.code, body.device_name)
    if paired is None:
        login_limiter.record_failure(ip)
        logger.info("API pairing with an invalid code from %s", ip)
        raise HTTPException(status_code=401, detail="Invalid or expired pairing code")

    user, token = paired
    logger.info("API pairing for %r from %s", user["username"], ip)
    return {"token": token, "user": user}


@app.delete("/api/v1/auth/token", status_code=204)
def logout(user: CurrentUser, users: Users) -> Response:
    """Revoke the token used for this request."""
    users.revoke_api_token(user["id"], user["token_id"])
    return Response(status_code=204)


@app.get("/api/v1/me")
def me(user: CurrentUser) -> Dict:
    return {"id": user["id"], "username": user["username"]}


# --- read: instances and dashboard ------------------------------------------------------


def _int(value) -> Optional[int]:
    return None if value is None or pd.isna(value) else int(value)


def _iso(value) -> Optional[str]:
    """ISO 8601 with the server's UTC offset. Stored dates are naive server-local time."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    moment = pd.Timestamp(value).floor("s").to_pydatetime()
    if moment.tzinfo is None:
        moment = moment.astimezone()  # naive: interpret in the process time zone (TZ)
    return moment.isoformat(timespec="seconds")


def _require_instance(tokens: TokenManager, user_id: int, name: str) -> None:
    if name not in {i["instance_name"] for i in tokens.list_instances(user_id)}:
        raise HTTPException(status_code=404, detail="Instance not found")


def _value(row: Optional[Dict], key: str) -> Any:
    return None if not row else row.get(key)


def _runway(ov: Overview) -> Dict:
    if ov.runway is not None:
        r = ov.runway
        return {
            "status": "ok",
            "days": _num(r.days),
            "date": _iso(r.date),
            "earliest": _iso(r.earliest),
            "latest": _iso(r.latest),
        }
    status = "not_growing" if ov.trend is not None and ov.free_gb is not None else "unknown"
    return {"status": status, "days": None, "date": None, "earliest": None, "latest": None}


def _metrics(ov: Overview) -> Dict:
    latest = ov.latest
    return {
        "series": _int(_value(latest, "total_series")),
        "series_delta": _int(ov.delta("total_series")),
        "episodes": _int(_value(latest, "total_episodes")),
        "episodes_delta": _int(ov.delta("total_episodes")),
        "storage_gb": _num(_value(latest, "total_storage_gb")),
        "storage_delta_gb": _num(ov.delta("total_storage_gb")),
        "disk_free_gb": _num(ov.free_gb),
        "disk_total_gb": _num(ov.total_gb),
        "runway": _runway(ov),
        "runway_with_reencode_days": (
            _num(ov.runway_with_reencode.days) if ov.runway_with_reencode else None
        ),
        "recoverable_gb": _num(ov.recoverable_gb),
        "candidate_count": ov.candidate_count,
        "outliers": _int(_value(latest, "outlier_count")),
        "outliers_delta": _int(ov.delta("outlier_count")),
    }


def _forecast(ov: Overview) -> Dict:
    points = [
        {"date": _iso(r["analysis_date"]), "storage_gb": _num(r["total_storage_gb"])}
        for r in (ov.trends.to_dict("records") if len(ov.trends) else [])
    ]
    trend = ov.trend
    if trend is None:
        return {
            "points": points,
            "gb_per_month": None,
            "r_squared": None,
            "capacity_gb": None,
            "projection": [],
        }
    end = (
        ov.runway.date
        if ov.runway
        else trend.last_date + pd.Timedelta(days=PROJECTION_DAYS_WITHOUT_RUNWAY)
    )
    ends = [trend.last_date, end]
    return {
        "points": points,
        "gb_per_month": _num(trend.gb_per_month),
        "r_squared": _num(trend.r_squared),
        # Same capacity line as the web chart: storage now plus the free space left
        "capacity_gb": _num(trend.last_value_gb + ov.free_gb) if ov.free_gb is not None else None,
        "projection": [
            {"date": _iso(d), "storage_gb": _num(gb)} for d, gb in zip(ends, trend.predict(ends))
        ],
    }


def _records(df: pd.DataFrame) -> List[Dict]:
    return df.to_dict("records") if len(df) else []


def _lists(db: HistoryDatabase, user_id: int, name: str, ov: Overview) -> Dict:
    full = ov.latest_full
    rows = db.load_analysis(user_id, full["analysis_date"], name) if full else None
    metric = (full or {}).get("outlier_metric", "avg_size_mb")
    comparison = (
        db.compare_dates(user_id, ov.previous["analysis_date"], ov.latest["analysis_date"], name)
        if ov.previous
        else None
    )
    return {
        "candidates": [
            {
                "series_id": int(r["series_id"]),
                "title": r["title"],
                "codec": r.get("primary_codec"),
                "quality": r.get("primary_quality"),
                "size_gb": _num(r.get("total_size_gb")),
                "mb_per_min": _num(r.get("mb_per_min")),
                "target_mb_per_min": _num(r.get("target_mb_per_min")),
                "saving_gb": _num(r.get("potential_savings_gb")),
            }
            for r in _records(dashboard.candidates(rows, TOP_ROWS))
        ],
        "outliers": [
            {
                "series_id": int(r["series_id"]),
                "title": r["title"],
                "codec": r["codec"],
                "metric": r["metric"],
                "value": _num(r["value"]),
                "times_avg": _num(r["times_avg"]),
                "z_score": _num(r["z_score"]),
                "kind": r["kind"],
                "why": r["why"],
            }
            for r in _records(dashboard.outliers(rows, metric, limit=TOP_ROWS))
        ],
        "changes": [
            {
                "series_id": int(r["series_id"]),
                "title": r["series_title"],
                "status": r["change"],
                "size_change_gb": _num(r["size_change_gb"]),
                "episodes_change": _int(r["episodes_change"]),
            }
            for r in _records(dashboard.changes(comparison, TOP_ROWS))
        ],
    }


def _schedule(schedule: Optional[Dict]) -> Optional[Dict]:
    if not schedule:
        return None
    return {
        "enabled": bool(schedule["enabled"]),
        "frequency_hours": _int(schedule["frequency_hours"]),
        "mode": schedule.get("mode"),
        "last_run": _iso(schedule.get("last_run")),
        "next_run": _iso(schedule.get("next_run")),
        "last_status": schedule.get("last_status"),
        "last_error": schedule.get("last_error"),
    }


@app.get("/api/v1/instances")
def instances(user: CurrentUser, tokens: Tokens) -> List[Dict]:
    """The user's Sonarr instances (never their URL or API key)."""
    return [
        {
            "name": i["instance_name"],
            "last_status": INSTANCE_STATUS.get(i["last_status"]),
            "last_checked_at": _iso(i["last_checked_at"]),
        }
        for i in tokens.list_instances(user["id"])
    ]


@app.get("/api/v1/instances/{name}/dashboard")
def instance_dashboard(name: str, user: CurrentUser, tokens: Tokens, db: History) -> Dict:
    """Everything the Dashboard shows for one instance, from saved history only."""
    _require_instance(tokens, user["id"], name)
    ov = load_overview(db, user["id"], name)
    latest = ov.latest
    return {
        "instance": name,
        "generated_at": _iso(datetime.now()),
        "latest_analysis": (
            {
                "date": _iso(latest["analysis_date"]),
                "mode": latest.get("mode"),
                "source": latest.get("source"),
                "triggered_by": latest.get("triggered_by"),
                "duration_s": _num(latest.get("duration_s")),
            }
            if latest
            else None
        ),
        "metrics": _metrics(ov),
        "forecast": _forecast(ov),
        **_lists(db, user["id"], name, ov),
        "schedule": _schedule(ov.schedule),
    }


@app.get("/api/v1/instances/{name}/series/{series_id}")
def series_detail(
    name: str, series_id: int, user: CurrentUser, tokens: Tokens, db: History
) -> Dict:
    """One series: its row in the newest analysis that has it, and its size history."""
    _require_instance(tokens, user["id"], name)
    history = db.get_time_series(user["id"], series_id, "total_size_gb", name)
    if history is None or len(history) == 0:
        raise HTTPException(status_code=404, detail="Series not found")
    rows = db.load_analysis(user["id"], history["analysis_date"].iloc[-1], name)
    row = rows[rows["series_id"] == series_id].iloc[0].to_dict()
    return {
        "series_id": series_id,
        "title": row["series_title"],
        "year": row.get("year"),
        "status": row.get("status"),
        "latest": {
            "date": _iso(row["analysis_date"]),
            "episode_count": _int(row.get("episode_count")),
            "size_gb": _num(row.get("total_size_gb")),
            "avg_size_mb": _num(row.get("avg_size_mb")),
            "mb_per_min": _num(row.get("mb_per_min")),
            "codec": row.get("primary_codec"),
            "quality": row.get("primary_quality"),
            "saving_gb": _num(row.get("potential_savings_gb")),
            "target_mb_per_min": _num(row.get("target_mb_per_min")),
            "z_score": _num(row.get("z_score")),
            "is_outlier": bool(row.get("is_outlier")),
        },
        "history": [
            {"date": _iso(d), "size_gb": _num(gb)}
            for d, gb in zip(history["analysis_date"], history["total_size_gb"])
        ],
    }
