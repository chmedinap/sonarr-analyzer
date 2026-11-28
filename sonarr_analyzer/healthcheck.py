"""
Docker healthcheck: `python -m sonarr_analyzer.healthcheck` exits 0 when the web app
(and the mobile API, unless disabled) answer, over https when TLS is self-signed.
"""

import os
import ssl
import sys
import urllib.request
from typing import List

from sonarr_analyzer import config

API_PORT = 8502
TIMEOUT_S = 5


def urls() -> List[str]:
    scheme = "https" if config.tls_mode() == "self-signed" else "http"
    web_port = os.environ.get("STREAMLIT_SERVER_PORT", "8501")
    checks = [f"{scheme}://localhost:{web_port}/_stcore/health"]
    if config.api_enabled():
        checks.append(f"{scheme}://localhost:{API_PORT}/api/v1/health")
    return checks


def check(url: str) -> bool:
    # Local probe of our own certificate: no hostname or CA check (the apps pin it)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S, context=context) as response:
            return response.status == 200
    except OSError:
        return False


def main() -> int:
    failed = [url for url in urls() if not check(url)]
    for url in failed:
        print(f"unhealthy: {url}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
