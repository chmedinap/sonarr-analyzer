"""
Read-only JSON API for the mobile apps (spec/SPEC-mobile-api.md), served by uvicorn on
its own port next to the Streamlit app. Run with: uvicorn sonarr_analyzer.api:app
"""

import logging
import os
import threading
import time
from collections import defaultdict, deque
from functools import lru_cache
from typing import Annotated, Deque, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

import sonarr_analyzer
from sonarr_analyzer import config
from sonarr_analyzer.auth import UserManager

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

API_VERSION = 1
MAX_FAILURES = 10
FAILURE_WINDOW_S = 10 * 60

app = FastAPI(
    title="Sonarr Analyzer API",
    version=sonarr_analyzer.__version__,
    openapi_url="/api/v1/openapi.json",
    docs_url=None,
    redoc_url=None,
)


@lru_cache(maxsize=1)
def get_user_manager() -> UserManager:
    return UserManager(config.users_db_path())


class FailureLimiter:
    """
    Failed sign-in attempts per client IP in a sliding window. Kept in memory.
    shortcut: per process, so uvicorn must run one worker; use a shared store to scale out
    """

    def __init__(self, max_failures: int = MAX_FAILURES, window_s: float = FAILURE_WINDOW_S):
        self.max_failures = max_failures
        self.window_s = window_s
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


login_limiter = FailureLimiter()
Users = Annotated[UserManager, Depends(get_user_manager)]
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
        "tls": "none",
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


@app.delete("/api/v1/auth/token", status_code=204)
def logout(user: CurrentUser, users: Users) -> Response:
    """Revoke the token used for this request."""
    users.revoke_api_token(user["id"], user["token_id"])
    return Response(status_code=204)


@app.get("/api/v1/me")
def me(user: CurrentUser) -> Dict:
    return {"id": user["id"], "username": user["username"]}
