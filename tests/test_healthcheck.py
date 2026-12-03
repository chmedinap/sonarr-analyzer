"""
Container healthcheck (sonarr_analyzer.healthcheck): http or https depending on
SONARR_ANALYZER_TLS, the web app always and the mobile API when it runs.
"""

import http.server
import ssl
import threading

import pytest

from sonarr_analyzer import config, healthcheck, tls


@pytest.fixture(autouse=True)
def _plain_env(monkeypatch):
    for var in ("SONARR_ANALYZER_TLS", "SONARR_ANALYZER_API", "STREAMLIT_SERVER_PORT"):
        monkeypatch.delenv(var, raising=False)


def test_checks_web_and_api_over_http_by_default():
    assert healthcheck.urls() == [
        "http://localhost:8501/_stcore/health",
        "http://localhost:8502/api/v1/health",
    ]


def test_checks_https_when_self_signed(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "self-signed")
    assert healthcheck.urls() == [
        "https://localhost:8501/_stcore/health",
        "https://localhost:8502/api/v1/health",
    ]


def test_skips_the_api_when_disabled(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_API", "0")
    monkeypatch.setenv("STREAMLIT_SERVER_PORT", "9000")
    assert healthcheck.urls() == ["http://localhost:9000/_stcore/health"]


def test_api_enabled_flag(monkeypatch):
    assert config.api_enabled()
    monkeypatch.setenv("SONARR_ANALYZER_API", "0")
    assert not config.api_enabled()


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


@pytest.fixture
def https_server(tmp_path):
    """A local HTTPS server with a freshly generated self-signed certificate."""
    cert, key = tls.ensure_self_signed(tmp_path)
    server = http.server.HTTPServer(("localhost", 0), _Ok)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://localhost:{server.server_port}/health"
    server.shutdown()


def test_accepts_the_self_signed_certificate(https_server):
    assert healthcheck.check(https_server)


def test_reports_a_server_that_is_down():
    assert not healthcheck.check("http://localhost:1/health")


def test_main_fails_if_any_endpoint_is_down(monkeypatch, https_server):
    monkeypatch.setattr(healthcheck, "urls", lambda: [https_server])
    assert healthcheck.main() == 0
    monkeypatch.setattr(healthcheck, "urls", lambda: [https_server, "http://localhost:1/x"])
    assert healthcheck.main() == 1


def test_demo_mode_checks_only_the_web_app(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    monkeypatch.delenv("SONARR_ANALYZER_API", raising=False)
    assert healthcheck.urls() == ["http://localhost:8501/_stcore/health"]
