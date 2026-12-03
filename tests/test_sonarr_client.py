"""
Tests for the Sonarr HTTP client.
"""

import pytest
import responses

from sonarr_analyzer import sonarr_client
from sonarr_analyzer.sonarr_client import SonarrClient, SonarrError, validate_url

BASE = "http://sonarr:8989"


def test_validate_url_adds_scheme_with_warning():
    ok, url, error, warning = validate_url(" sonarr:8989/ ")
    assert ok and url == BASE and not error and warning


def test_validate_url_rejects_other_schemes():
    assert validate_url("ftp://sonarr")[0] is False


def test_client_normalises_url_without_scheme():
    client = SonarrClient("sonarr:8989", "key")
    assert client.base_url == BASE
    assert client.url_warning


def test_client_rejects_invalid_url():
    with pytest.raises(SonarrError, match="Invalid URL"):
        SonarrClient("file:///etc/passwd", "key")


@responses.activate
def test_get_series_sends_api_key():
    responses.get(f"{BASE}/api/v3/series", json=[{"id": 1}])
    assert SonarrClient(BASE, "secret").get_series() == [{"id": 1}]
    assert responses.calls[0].request.headers["X-Api-Key"] == "secret"


@responses.activate
def test_get_episode_files_passes_series_id():
    responses.get(f"{BASE}/api/v3/episodefile", json=[])
    SonarrClient(BASE, "k").get_episode_files(7)
    assert "seriesId=7" in responses.calls[0].request.url


@pytest.mark.parametrize(
    "status, message",
    [(401, "Authentication failed"), (403, "forbidden"), (404, "not found"), (500, "server error")],
)
@responses.activate
def test_http_errors_become_sonarr_errors(status, message):
    responses.get(f"{BASE}/api/v3/series", status=status)
    with pytest.raises(SonarrError, match=message):
        SonarrClient(BASE, "k").get_series()


@responses.activate
def test_non_list_response_is_rejected():
    responses.get(f"{BASE}/api/v3/series", json={"error": "nope"})
    with pytest.raises(SonarrError, match="expected list"):
        SonarrClient(BASE, "k").get_series()


@responses.activate
def test_test_connection_reports_version():
    responses.get(f"{BASE}/api/v3/system/status", json={"appName": "Sonarr", "version": "4.0"})
    assert SonarrClient(BASE, "k").test_connection() == (True, "Connected to Sonarr v4.0")


def test_connection_refused_is_reported():
    client = SonarrClient("http://127.0.0.1:1", "k", timeout=1, retries=0)
    with pytest.raises(SonarrError, match="Connection failed"):
        client.get_series()


def test_validate_url_requires_host():
    assert validate_url("http://")[2] == "URL has no host"


def test_validate_url_rejects_malformed_port():
    assert validate_url("http://sonarr:notaport")[0] is False


def test_allowed_hosts(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_ALLOWED_HOSTS", "sonarr, 10.0.0.5:8989")
    assert validate_url("http://sonarr:8989")[0]
    assert validate_url("http://10.0.0.5:8989")[0]
    assert not validate_url("http://10.0.0.5:9999")[0]
    ok, _, error, _ = validate_url("http://169.254.169.254/latest")
    assert not ok and "not in SONARR_ANALYZER_ALLOWED_HOSTS" in error


@responses.activate
def test_oversized_declared_response_is_rejected(monkeypatch):
    monkeypatch.setattr(sonarr_client, "MAX_RESPONSE_BYTES", 10)
    responses.get(f"{BASE}/api/v3/series", body="[]" * 10, headers={"Content-Length": "20"})
    with pytest.raises(SonarrError, match="larger than"):
        SonarrClient(BASE, "k").get_series()


@responses.activate
def test_oversized_streamed_response_is_rejected(monkeypatch):
    monkeypatch.setattr(sonarr_client, "MAX_RESPONSE_BYTES", 10)
    monkeypatch.setattr(sonarr_client, "_CHUNK_BYTES", 4)
    responses.get(
        f"{BASE}/api/v3/series", body="[" + "1," * 20 + "1]", auto_calculate_content_length=False
    )
    with pytest.raises(SonarrError, match="larger than"):
        SonarrClient(BASE, "k").get_series()


@responses.activate
def test_api_key_never_follows_a_redirect_to_another_host():
    """E.g. Sonarr behind Authelia/Authentik redirecting to its login portal."""
    responses.get(
        f"{BASE}/api/v3/series",
        status=302,
        headers={"Location": "https://auth.example.com/login"},
    )
    responses.get("https://auth.example.com/login", json=[])

    with pytest.raises(SonarrError, match="redirected the request \\(HTTP 302\\)"):
        SonarrClient(BASE, "secret").get_series()
    assert [c.request.url for c in responses.calls] == [f"{BASE}/api/v3/series"]


def test_demo_mode_never_builds_a_client(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    with pytest.raises(SonarrError, match="demo"):
        SonarrClient("http://sonarr.invalid:8989", "key")
