"""
Mobile API (sonarr_analyzer.api): the v1 contract in spec/SPEC-mobile-api.md.
"""

import pytest
from fastapi.testclient import TestClient

import sonarr_analyzer
from sonarr_analyzer.api import app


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
