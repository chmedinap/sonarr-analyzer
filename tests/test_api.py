"""
Mobile API (sonarr_analyzer.api): the v1 contract (https://sonarr-analyzer.dev/docs/api/).
"""

import hashlib
import json
import math
import os
import sqlite3
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import sonarr_analyzer
from sonarr_analyzer import api
from sonarr_analyzer.api import app
from sonarr_analyzer.auth import MAX_FAILED_ATTEMPTS, UserManager
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.library import candidates_table, changes_table, outliers_table

FIXTURES = Path(__file__).parent / "fixtures" / "api"


@pytest.fixture
def client():
    return TestClient(app)


def test_health_reports_versions_without_auth(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "server_version": sonarr_analyzer.__version__,
        "api_version": 1,
        "tls": "none",
    }


def test_health_reports_self_signed_tls(client, monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "self-signed")
    assert client.get("/api/v1/health").json()["tls"] == "self-signed"


def test_responses_carry_security_headers(client, users):
    for response in (client.get("/api/v1/health"), _login(client)):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["cache-control"] == "no-store"


def test_openapi_schema_is_served_under_v1(client):
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health" in response.json()["paths"]


def test_interactive_docs_are_disabled(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404


# --- auth ------------------------------------------------------------------------------


@pytest.fixture
def users(tmp_path):
    manager = UserManager(str(tmp_path / "users.db"))
    manager.create_user("alice", "password123")
    app.dependency_overrides[api.get_user_manager] = lambda: manager
    yield manager
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(api, "login_limiter", api.FailureLimiter())


def _login(client, password="password123", username="alice"):
    return client.post(
        "/api/v1/auth/token",
        json={"username": username, "password": password, "device_name": "Test phone"},
    )


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_returns_a_token_that_authenticates(client, users):
    response = _login(client)

    assert response.status_code == 201
    body = response.json()
    assert body["user"] == {"id": users.get_user_by_username("alice")["id"], "username": "alice"}
    me = client.get("/api/v1/me", headers=_bearer(body["token"]))
    assert me.status_code == 200
    assert me.json() == body["user"]
    assert users.list_api_tokens(body["user"]["id"])[0]["device_name"] == "Test phone"


def test_wrong_password_is_401_and_counts_towards_lockout(client, users):
    for _ in range(MAX_FAILED_ATTEMPTS):
        response = _login(client, password="wrong-password")
        assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"

    locked = _login(client)
    assert locked.status_code == 401
    assert "Too many failed attempts" in locked.json()["detail"]


def test_sign_in_errors_do_not_reveal_internals(client, users, monkeypatch):
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked (/app/data/users.db)")

    monkeypatch.setattr("sonarr_analyzer.auth.connect", broken)
    response = _login(client)
    assert response.status_code == 401
    assert response.json()["detail"] == "Sign-in failed"


def test_eleventh_failure_from_one_ip_is_rate_limited(client, users):
    for _ in range(10):
        assert _login(client, username="nobody").status_code == 401

    assert _login(client).status_code == 429
    other_ip = TestClient(app, client=("10.0.0.2", 50000))
    assert _login(other_ip).status_code == 201


def test_rate_limit_window_expires(client, users, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: now[0])
    for _ in range(10):
        _login(client, username="nobody")
    assert _login(client).status_code == 429

    now[0] += api.FAILURE_WINDOW_S + 1
    assert _login(client).status_code == 201


def test_limiter_forgets_ips_that_never_come_back(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: now[0])
    limiter = api.FailureLimiter(max_failures=2, window_s=60, max_tracked_ips=100)

    for i in range(100):
        limiter.record_failure(f"2001:db8::{i}")  # one try each, never seen again
    now[0] += 61
    for i in range(50):
        limiter.record_failure(f"2001:db8:1::{i}")

    assert len(limiter._failures) <= 100


def test_limiter_keeps_ips_still_inside_the_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: now[0])
    limiter = api.FailureLimiter(max_failures=2, window_s=60, max_tracked_ips=3)
    limiter.record_failure("attacker")
    limiter.record_failure("attacker")

    for i in range(10):
        limiter.record_failure(f"other-{i}")

    assert limiter.blocked("attacker")


def test_missing_or_invalid_token_is_401(client, users):
    missing = client.get("/api/v1/me")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert client.get("/api/v1/me", headers=_bearer("sa_bogus")).status_code == 401
    assert client.get("/api/v1/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_token_in_query_string_is_ignored(client, users):
    token = _login(client).json()["token"]
    assert client.get(f"/api/v1/me?token={token}").status_code == 401
    assert client.get(f"/api/v1/me?access_token={token}").status_code == 401


def test_database_failure_is_a_server_error_not_a_sign_out(users, monkeypatch):
    """A 401 makes the apps forget the device; a broken database must not look like one."""
    token = users.create_api_token(users.get_user_by_username("alice")["id"], "phone")

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("sonarr_analyzer.auth.connect", locked)
    response = TestClient(app, raise_server_exceptions=False).get(
        "/api/v1/me", headers=_bearer(token)
    )
    assert response.status_code == 500


def test_logout_revokes_only_the_current_token(client, users):
    first = _login(client).json()["token"]
    second = _login(client).json()["token"]

    assert client.delete("/api/v1/auth/token", headers=_bearer(first)).status_code == 204
    assert client.get("/api/v1/me", headers=_bearer(first)).status_code == 401
    assert client.get("/api/v1/me", headers=_bearer(second)).status_code == 200


def test_auth_logs_never_contain_secrets(client, users, caplog):
    caplog.set_level("DEBUG")
    token = _login(client).json()["token"]
    _login(client, password="wrong-password")
    client.delete("/api/v1/auth/token", headers=_bearer(token))

    assert token not in caplog.text
    assert "password123" not in caplog.text
    assert "wrong-password" not in caplog.text
    assert "alice" in caplog.text  # events are logged, just not secrets


def _pair(client, code, device_name="Paired phone"):
    return client.post("/api/v1/auth/pair", json={"code": code, "device_name": device_name})


def test_pairing_code_from_the_web_signs_in_once(client, users):
    alice = users.get_user_by_username("alice")["id"]
    code = users.create_pairing_code(alice)

    response = _pair(client, code)

    assert response.status_code == 201
    body = response.json()
    assert body["user"] == {"id": alice, "username": "alice"}
    assert client.get("/api/v1/me", headers=_bearer(body["token"])).status_code == 200
    again = _pair(client, code)
    assert again.status_code == 401
    assert again.json()["detail"] == "Invalid or expired pairing code"


def test_guessing_pairing_codes_is_rate_limited(client, users):
    for _ in range(10):
        assert _pair(client, "guess").status_code == 401
    code = users.create_pairing_code(users.get_user_by_username("alice")["id"])
    assert _pair(client, code).status_code == 429
    assert _login(client).status_code == 429  # one budget for both ways in


def test_pairing_logs_never_contain_the_code_or_token(client, users, caplog):
    caplog.set_level("DEBUG")
    code = users.create_pairing_code(users.get_user_by_username("alice")["id"])
    token = _pair(client, code).json()["token"]
    assert code not in caplog.text
    assert token not in caplog.text
    assert "alice" in caplog.text


# --- read: instances and dashboard -------------------------------------------------------


@pytest.fixture
def utc(monkeypatch):
    """Stored dates are server-local; pin the zone so offsets are deterministic."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def library(tmp_path, users, utc):
    """alice has instances "home" (3 full analyses + schedule) and "empty"; bob has "bobs"."""
    tokens = TokenManager(str(tmp_path / "tokens.db"), str(tmp_path / ".master.key"))
    history = HistoryDatabase(str(tmp_path / "history.db"))
    app.dependency_overrides[api.get_token_manager] = lambda: tokens
    app.dependency_overrides[api.get_history_db] = lambda: history

    users.create_user("bob", "password123")
    alice = users.get_user_by_username("alice")["id"]
    bob = users.get_user_by_username("bob")["id"]
    for uid, name in ((alice, "home"), (alice, "empty"), (bob, "bobs")):
        tokens.save_token(uid, "http://sonarr:8989", "secret-sonarr-key", name)
    tokens.record_status(alice, "home", True, "Connected")
    conn = sqlite3.connect(tmp_path / "tokens.db")
    conn.execute(
        "UPDATE user_tokens SET last_checked_at='2026-10-01T03:05:00' WHERE last_status IS NOT NULL"
    )
    conn.commit()
    conn.close()

    stats = {
        "metric": "mb_per_min",
        "mean": 38.0,
        "std": 30.0,
        "outlier_count": 1,
        "outlier_percentage": 33.3,
    }
    for i, day in enumerate(("2026-09-01", "2026-09-15", "2026-10-01")):
        df = pd.DataFrame(
            {
                "series_id": [1, 2, 3],
                "title": ["Alpha", "Beta", "Gamma"],
                "year": ["2019", "2021", "2015"],
                "status": ["continuing", "ended", "ended"],
                "episode_count": [10, 5, 8 + i],
                "total_size_gb": [50.0 + i * 10, 20.0, 30.0 - i],
                "avg_size_mb": [5120.0, 4096.0, 3840.0],
                "z_score": [2.5, -0.5, -1.0],
                "is_outlier": [True, False, False],
                "primary_quality": ["Bluray-1080p", "WEBDL-1080p", "HDTV-720p"],
                "primary_codec": ["H.264", "HEVC", "H.264"],
                "mb_per_min": [80.0, 20.0, float("nan")],
                "total_minutes": [600.0, 250.0, 400.0],
                "potential_savings_gb": [25.0, 0.0, 2.0],
                "target_mb_per_min": [40.0, None, 7.5],
            }
        )
        history.save_analysis(
            alice,
            df,
            stats,
            f"{day} 03:00:00",
            instance_name="home",
            disk_total_gb=13000,
            disk_free_gb=2100 - i * 30,
            recoverable_gb=27.0,
            candidate_count=2,
            source="scheduled",
            duration_s=42.5,
        )
    history.save_schedule(alice, "home", 24)
    conn = sqlite3.connect(tmp_path / "history.db")
    conn.execute(
        "UPDATE schedules SET next_run='2026-10-02 03:00:00', last_run='2026-10-01 03:00:00', "
        "last_status='ok'"
    )
    conn.commit()
    conn.close()
    yield {"alice": alice, "bob": bob, "history": history}


@pytest.fixture
def alice_token(client, library):
    return _login(client).json()["token"]


def _get(client, path, token):
    return client.get(f"/api/v1{path}", headers=_bearer(token))


def _golden(name, payload):
    """Compare with tests/fixtures/api/<name>.json (UPDATE_API_FIXTURES=1 rewrites it).
    The apps copy these files: they are the contract examples."""
    path = FIXTURES / f"{name}.json"
    if os.environ.get("UPDATE_API_FIXTURES") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    assert _rounded(payload) == _rounded(json.loads(path.read_text()))


def _rounded(value):
    """Floats to 6 decimals: numpy's least squares differs in the last digits between
    amd64 (CI) and arm64, which would fail an exact comparison."""
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def _without_generated_at(payload):
    assert payload.pop("generated_at").endswith("+00:00")
    return payload


def _walk(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)


def test_read_endpoints_need_a_token(client, library):
    assert client.get("/api/v1/instances").status_code == 401
    assert client.get("/api/v1/instances/home/dashboard").status_code == 401


def test_instances_lists_only_own_instances_without_sonarr_secrets(client, alice_token):
    response = _get(client, "/instances", alice_token)

    assert response.status_code == 200
    body = response.json()
    assert [i["name"] for i in body] == ["empty", "home"]
    assert body[1]["last_status"] == "ok"
    assert body[0]["last_status"] is None
    assert "secret-sonarr-key" not in response.text
    assert "sonarr:8989" not in response.text


def test_health_and_instances_fixtures(client, alice_token):
    _golden("health", client.get("/api/v1/health").json())
    _golden("instances", _get(client, "/instances", alice_token).json())


def test_dashboard_matches_the_contract_fixture(client, alice_token):
    response = _get(client, "/instances/home/dashboard", alice_token)
    assert response.status_code == 200
    _golden("dashboard", _without_generated_at(response.json()))


def test_dashboard_without_analyses(client, alice_token):
    response = _get(client, "/instances/empty/dashboard", alice_token)
    assert response.status_code == 200
    body = _without_generated_at(response.json())
    assert body["latest_analysis"] is None
    assert body["candidates"] == body["outliers"] == body["changes"] == []
    assert body["schedule"] is None
    assert all(v is None for k, v in body["metrics"].items() if k != "runway")
    assert body["metrics"]["runway"]["status"] == "unknown"
    _golden("dashboard_empty", body)


def test_dashboard_lists_what_the_web_lists(client, alice_token, library):
    body = _get(client, "/instances/home/dashboard", alice_token).json()
    history, alice = library["history"], library["alice"]
    rows = history.load_analysis(alice, "2026-10-01 03:00:00", "home")
    comparison = history.compare_dates(alice, "2026-09-15 03:00:00", "2026-10-01 03:00:00", "home")

    assert [c["title"] for c in body["candidates"]] == list(candidates_table(rows)["Series"])
    assert [o["title"] for o in body["outliers"]] == list(
        outliers_table(rows, "mb_per_min")["Series"]
    )
    assert [c["title"] for c in body["changes"]] == list(changes_table(comparison)["Series"])
    assert body["metrics"]["series"] == 3
    assert body["metrics"]["storage_delta_gb"] == pytest.approx(9.0)


def test_dashboard_lists_are_capped_at_five(client, alice_token, library):
    history, alice = library["history"], library["alice"]
    many = pd.DataFrame(
        {
            "series_id": list(range(1, 9)),
            "title": [f"S{i}" for i in range(1, 9)],
            "episode_count": [10] * 8,
            "total_size_gb": [100.0] * 8,
            "avg_size_mb": [5000.0] * 8,
            "z_score": [3.0] * 8,
            "is_outlier": [True] * 8,
            "primary_codec": ["H.264"] * 8,
            "mb_per_min": [80.0] * 8,
            "potential_savings_gb": [10.0 + i for i in range(8)],
        }
    )
    history.save_analysis(
        alice,
        many,
        {
            "metric": "mb_per_min",
            "mean": 80.0,
            "std": 1.0,
            "outlier_count": 8,
            "outlier_percentage": 100.0,
        },
        "2026-10-15 03:00:00",
        instance_name="home",
    )

    body = _get(client, "/instances/home/dashboard", alice_token).json()
    assert len(body["candidates"]) == len(body["outliers"]) == len(body["changes"]) == 5


def test_dashboard_has_no_nan_and_no_secrets(client, alice_token):
    response = _get(client, "/instances/home/dashboard", alice_token)
    assert "NaN" not in response.text
    assert "secret-sonarr-key" not in response.text
    for _, value in _walk(response.json()):
        assert not (isinstance(value, float) and math.isnan(value))


def test_dashboard_dates_carry_the_server_offset(client, alice_token, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    body = _get(client, "/instances/home/dashboard", alice_token).json()
    assert body["latest_analysis"]["date"] == "2026-10-01T03:00:00-04:00"
    assert body["schedule"]["next_run"] == "2026-10-02T03:00:00-04:00"


def test_dashboard_of_another_users_instance_is_404(client, alice_token):
    assert _get(client, "/instances/bobs/dashboard", alice_token).status_code == 404
    assert _get(client, "/instances/nope/dashboard", alice_token).status_code == 404


# --- read: series detail ---------------------------------------------------------------


def test_series_detail_matches_the_contract_fixture(client, alice_token):
    response = _get(client, "/instances/home/series/3", alice_token)
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Gamma"
    assert [h["size_gb"] for h in body["history"]] == [30.0, 29.0, 28.0]
    assert body["latest"]["date"] == "2026-10-01T03:00:00+00:00"
    assert body["latest"]["mb_per_min"] is None
    _golden("series", body)


def test_series_detail_404_for_unknown_series_or_foreign_instance(client, alice_token, library):
    assert _get(client, "/instances/home/series/999", alice_token).status_code == 404
    assert _get(client, "/instances/empty/series/1", alice_token).status_code == 404
    assert _get(client, "/instances/bobs/series/1", alice_token).status_code == 404


def test_series_detail_of_alices_library_is_404_for_bob(client, alice_token):
    bob_token = _login(client, username="bob").json()["token"]
    assert _get(client, "/instances/home/series/1", bob_token).status_code == 404


# --- every endpoint: no secrets, no NaN --------------------------------------------------


def test_no_endpoint_leaks_secrets_or_nan(client, alice_token, users):
    forbidden = [
        "secret-sonarr-key",
        "sonarr:8989",
        "sonarr_url",
        "api_token",
        "token_hash",
        "password",
        hashlib.sha256(alice_token.encode()).hexdigest(),
        "NaN",
    ]
    params = {"name": "home", "series_id": "1"}
    checked = []
    for route in app.routes:
        if "GET" not in getattr(route, "methods", ()) or not route.path.startswith("/api/v1"):
            continue
        path = route.path.format(**params)
        response = client.get(path, headers=_bearer(alice_token))
        assert response.status_code == 200, path
        if path.endswith("openapi.json"):
            continue  # the schema names fields (e.g. "password" in LoginRequest), not values
        for needle in forbidden:
            assert needle not in response.text, (path, needle)
        checked.append(route.path)

    assert set(checked) >= {
        "/api/v1/health",
        "/api/v1/me",
        "/api/v1/instances",
        "/api/v1/instances/{name}/dashboard",
        "/api/v1/instances/{name}/series/{series_id}",
    }


def test_demo_mode_serves_no_api(client, users, monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    assert client.get("/api/v1/health").status_code == 404
    login = client.post("/api/v1/auth/token", json={"username": "alice", "password": "x"})
    assert login.status_code == 404
    assert client.get("/api/v1/openapi.json").status_code == 404
