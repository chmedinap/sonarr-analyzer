"""
Self-signed HTTPS (sonarr_analyzer.tls): certificate generation and its fingerprint.
"""

import datetime
import ipaddress
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from sonarr_analyzer import config, tls

ROOT = Path(__file__).parent.parent


def _cert(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def _sans(cert):
    return cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value


def test_generates_a_p256_certificate_valid_for_ten_years(tmp_path):
    cert_path, key_path = tls.ensure_self_signed(tmp_path)

    assert cert_path == tmp_path / "tls" / "cert.pem"
    assert key_path == tmp_path / "tls" / "key.pem"
    cert = _cert(cert_path)
    assert isinstance(cert.public_key().curve, ec.SECP256R1)
    assert cert.issuer == cert.subject
    days = (cert.not_valid_after_utc - cert.not_valid_before_utc).days
    assert 3650 <= days <= 3660
    assert cert.not_valid_before_utc <= datetime.datetime.now(datetime.timezone.utc)


def test_private_key_is_only_readable_by_its_owner(tmp_path):
    _, key_path = tls.ensure_self_signed(tmp_path)
    assert os.stat(key_path).st_mode & 0o777 == 0o600


def test_existing_certificate_is_kept(tmp_path):
    cert_path, _ = tls.ensure_self_signed(tmp_path)
    before = tls.fingerprint(cert_path)

    tls.ensure_self_signed(tmp_path)

    assert tls.fingerprint(cert_path) == before


def test_half_written_pair_is_regenerated(tmp_path):
    cert_path, key_path = tls.ensure_self_signed(tmp_path)
    before = tls.fingerprint(cert_path)
    cert_path.unlink()

    tls.ensure_self_signed(tmp_path)

    assert cert_path.exists() and key_path.exists()
    assert tls.fingerprint(cert_path) != before


def test_names_cover_localhost_the_container_and_configured_hosts(tmp_path):
    cert_path, _ = tls.ensure_self_signed(tmp_path, ["nas.local", "192.168.1.10"])

    sans = _sans(_cert(cert_path))
    dns = sans.get_values_for_type(x509.DNSName)
    ips = sans.get_values_for_type(x509.IPAddress)
    assert {"localhost", socket.gethostname(), "nas.local"} <= set(dns)
    assert {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("192.168.1.10")} <= set(ips)


def test_fingerprint_is_the_sha256_of_the_der_certificate(tmp_path):
    cert_path, _ = tls.ensure_self_signed(tmp_path)
    expected = _cert(cert_path).fingerprint(hashes.SHA256()).hex()
    assert tls.fingerprint(cert_path) == expected
    assert len(expected) == 64 and expected == expected.lower()


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_fingerprint_matches_openssl(tmp_path):
    cert_path, _ = tls.ensure_self_signed(tmp_path)
    out = subprocess.run(
        ["openssl", "x509", "-noout", "-fingerprint", "-sha256", "-in", str(cert_path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.split("=", 1)[1].strip().replace(":", "").lower() == tls.fingerprint(cert_path)


def test_tls_mode_defaults_to_none_and_rejects_unknown_values(monkeypatch):
    monkeypatch.delenv("SONARR_ANALYZER_TLS", raising=False)
    assert config.tls_mode() == "none"
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "Self-Signed")
    assert config.tls_mode() == "self-signed"
    monkeypatch.setenv("SONARR_ANALYZER_TLS", "letsencrypt")
    with pytest.raises(ValueError, match="SONARR_ANALYZER_TLS"):
        config.tls_mode()


def test_tls_hostnames_are_comma_separated(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_TLS_HOSTNAMES", " nas.local, 192.168.1.10 ,,")
    assert config.tls_hostnames() == ["nas.local", "192.168.1.10"]


def _run_main(tmp_path, **env):
    return subprocess.run(
        [sys.executable, "-m", "sonarr_analyzer.tls"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "SONARR_ANALYZER_DATA_DIR": str(tmp_path), **env},
    )


def test_module_creates_the_certificate_and_prints_its_fingerprint(tmp_path):
    result = _run_main(
        tmp_path, SONARR_ANALYZER_TLS="self-signed", SONARR_ANALYZER_TLS_HOSTNAMES="nas.local"
    )

    assert result.returncode == 0, result.stderr
    fp = tls.fingerprint(tmp_path / "tls" / "cert.pem")
    assert fp in result.stdout
    assert "nas.local" in _sans(_cert(tmp_path / "tls" / "cert.pem")).get_values_for_type(
        x509.DNSName
    )


def test_module_creates_nothing_without_self_signed_mode(tmp_path):
    result = _run_main(tmp_path, SONARR_ANALYZER_TLS="none")
    assert result.returncode == 0
    assert not (tmp_path / "tls").exists()


def test_module_fails_on_an_unknown_tls_mode(tmp_path):
    result = _run_main(tmp_path, SONARR_ANALYZER_TLS="letsencrypt")
    assert result.returncode != 0
    assert "SONARR_ANALYZER_TLS" in result.stderr
    assert not (tmp_path / "tls").exists()
