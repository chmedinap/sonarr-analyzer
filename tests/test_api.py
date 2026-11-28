"""
Mobile API (sonarr_analyzer.api): the v1 contract in spec/SPEC-mobile-api.md.
"""

import pytest
from fastapi.testclient import TestClient

import sonarr_analyzer
from sonarr_analyzer import api
from sonarr_analyzer.api import app
from sonarr_analyzer.auth import MAX_FAILED_ATTEMPTS, UserManager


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
