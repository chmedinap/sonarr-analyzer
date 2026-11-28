"""
Read-only JSON API for the mobile apps (spec/SPEC-mobile-api.md), served by uvicorn on
its own port next to the Streamlit app. Run with: uvicorn sonarr_analyzer.api:app
"""

from typing import Dict

from fastapi import FastAPI

import sonarr_analyzer

API_VERSION = 1

app = FastAPI(
    title="Sonarr Analyzer API",
    version=sonarr_analyzer.__version__,
    openapi_url="/api/v1/openapi.json",
    docs_url=None,
    redoc_url=None,
)


@app.get("/api/v1/health")
def health() -> Dict:
    """Server and API version, so a client can tell whether it is compatible."""
    return {
        "server_version": sonarr_analyzer.__version__,
        "api_version": API_VERSION,
        "tls": "none",
    }
