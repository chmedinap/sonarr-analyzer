"""
Thin HTTP client for the Sonarr v3 API.
"""

import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ReadTimeoutError
from urllib3.util.retry import Retry

from sonarr_analyzer import config

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10
DEFAULT_RETRIES = 2
# Guard against a URL that points at something huge instead of the Sonarr API
MAX_RESPONSE_BYTES = 200 * 1024**2
_CHUNK_BYTES = 1024**2


class SonarrError(Exception):
    """A user-presentable error talking to Sonarr."""


def validate_url(url: str) -> Tuple[bool, str, str, str]:
    """
    Returns (is_valid, sanitized_url, error, warning).

    When SONARR_ANALYZER_ALLOWED_HOSTS is set, only those hosts are accepted.
    """
    if not url:
        return False, "", "URL cannot be empty", ""
    # Check the scheme before trimming slashes, or "http://" would become "http:"
    url = url.strip()
    warning = ""
    if not url.startswith(("http://", "https://")):
        if "://" in url:
            return False, "", "Only HTTP and HTTPS schemes are allowed", ""
        url = "http://" + url
        warning = "No scheme provided, defaulting to HTTP. Consider using HTTPS for security."
    url = url.rstrip("/")

    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False, "", "Malformed URL", ""
    if not host:
        return False, "", "URL has no host", ""

    allowed = config.allowed_sonarr_hosts()
    if allowed:
        candidates = {host, f"{host}:{port}"} if port else {host}
        if not candidates & set(allowed):
            return False, "", f"Host '{host}' is not in SONARR_ANALYZER_ALLOWED_HOSTS", ""
    return True, url, "", warning


class SonarrClient:
    """
    Session-backed Sonarr client. Safe to share across worker threads: the
    connection pool is sized for `pool_size` concurrent requests.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: int = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        pool_size: int = 10,
    ):
        if config.demo_enabled():  # a UI path the demo missed fails loudly instead of connecting
            raise SonarrError("The demo never connects to Sonarr")
        is_valid, url, error, warning = validate_url(base_url)
        if not is_valid:
            raise SonarrError(f"Invalid URL: {error}")
        self.base_url = url
        self.url_warning = warning
        self.timeout = timeout

        self.session = requests.Session()
        self.session.headers.update({"X-Api-Key": api_key})
        retry = Retry(
            total=retries,
            connect=retries,
            read=retries,
            status=retries,
            backoff_factor=0.5,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=pool_size, pool_maxsize=pool_size)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "SonarrClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _get(self, endpoint: str, params: Optional[Dict] = None) -> Any:
        url = f"{self.base_url}/{endpoint}"
        try:
            # No redirects: requests would resend X-Api-Key to whatever host they point at
            response = self.session.get(
                url, timeout=self.timeout, params=params, stream=True, allow_redirects=False
            )
        except requests.exceptions.Timeout:
            raise SonarrError(f"Request timeout after {self.timeout}s") from None
        except (requests.exceptions.ConnectionError, requests.exceptions.RetryError) as e:
            # Exhausted read-timeout retries surface as ConnectionError(MaxRetryError)
            reason = getattr(e.args[0], "reason", None) if e.args else None
            if isinstance(reason, ReadTimeoutError):
                raise SonarrError(f"Request timeout after {self.timeout}s") from None
            raise SonarrError("Connection failed: Check URL and network connectivity") from None
        except requests.exceptions.RequestException as e:
            raise SonarrError(f"Request error: {e}") from None

        with response:
            if response.status_code == 401:
                raise SonarrError("Authentication failed: Invalid API key")
            if response.status_code == 403:
                raise SonarrError("Access forbidden: Check API key permissions")
            if response.status_code == 404:
                raise SonarrError("Endpoint not found: Check Sonarr URL and version")
            if response.status_code >= 500:
                raise SonarrError(f"Sonarr server error: {response.status_code}")
            if 300 <= response.status_code < 400:
                raise SonarrError(
                    f"Sonarr redirected the request (HTTP {response.status_code}): check the "
                    "URL (http vs https, or a login proxy in front of Sonarr)"
                )
            if not response.ok:
                raise SonarrError(f"Unexpected response: HTTP {response.status_code}")
            body = self._read_body(response)
        try:
            return json.loads(body)
        except ValueError:
            raise SonarrError("Invalid JSON response from Sonarr") from None

    def _read_body(self, response: requests.Response) -> bytes:
        """Read the body in chunks, refusing anything larger than MAX_RESPONSE_BYTES."""
        too_large = SonarrError(
            f"Response larger than {MAX_RESPONSE_BYTES // 1024**2} MB: "
            "check that the URL points at Sonarr"
        )
        declared = response.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise too_large
        chunks = []
        size = 0
        try:
            for chunk in response.iter_content(_CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise too_large
                chunks.append(chunk)
        except requests.exceptions.RequestException:
            raise SonarrError("Connection interrupted while reading the response") from None
        return b"".join(chunks)

    def _get_list(self, endpoint: str, params: Optional[Dict] = None) -> List[Dict]:
        data = self._get(endpoint, params)
        if not isinstance(data, list):
            raise SonarrError(
                f"Unexpected response format: expected list, got {type(data).__name__}"
            )
        return data

    def system_status(self) -> Dict:
        data = self._get("api/v3/system/status")
        if not isinstance(data, dict):
            raise SonarrError("Unexpected response format from system/status")
        return data

    def test_connection(self) -> Tuple[bool, str]:
        try:
            data = self.system_status()
        except SonarrError as e:
            return False, str(e)
        return True, f"Connected to {data.get('appName', 'Sonarr')} v{data.get('version', '?')}"

    def get_series(self) -> List[Dict]:
        return self._get_list("api/v3/series")

    def get_episode_files(self, series_id: int) -> List[Dict]:
        return self._get_list("api/v3/episodefile", {"seriesId": series_id})

    def get_disk_space(self) -> List[Dict]:
        return self._get_list("api/v3/diskspace")

    def get_root_folders(self) -> List[Dict]:
        return self._get_list("api/v3/rootfolder")
