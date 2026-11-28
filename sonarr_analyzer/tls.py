"""
Self-signed HTTPS: a certificate and key in <data dir>/tls, created once, for the web
app and the mobile API. The apps pin its SHA-256 fingerprint instead of trusting a CA.
Run `python -m sonarr_analyzer.tls` to create it (if missing) and print the fingerprint.
"""

import datetime
import ipaddress
import os
import socket
import sys
from pathlib import Path
from typing import List, Sequence, Tuple, Union

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from sonarr_analyzer import config

VALID_DAYS = 3652  # ten years: pinned, so expiry would only force everyone to re-pair


def paths(data_dir: Union[str, Path]) -> Tuple[Path, Path]:
    tls_dir = Path(data_dir) / "tls"
    return tls_dir / "cert.pem", tls_dir / "key.pem"


def _names(extra: Sequence[str]) -> List[x509.GeneralName]:
    names: List[x509.GeneralName] = []
    for name in dict.fromkeys(["localhost", "127.0.0.1", socket.gethostname(), *extra]):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            names.append(x509.DNSName(name))
    return names


def ensure_self_signed(
    data_dir: Union[str, Path], hostnames: Sequence[str] = ()
) -> Tuple[Path, Path]:
    """Create the certificate and key unless both exist. Returns (cert, key) paths."""
    cert_path, key_path = paths(data_dir)
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    cert_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (cert_path, key_path):  # a half-written pair from an interrupted start
        stale.unlink(missing_ok=True)

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sonarr Analyzer")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(_names(hostnames)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    # Key first, created 0600 directly (never briefly readable), then the certificate
    fd = os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def fingerprint(cert_path: Union[str, Path]) -> str:
    """SHA-256 of the certificate (DER), lowercase hex: what the apps pin."""
    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    return cert.fingerprint(hashes.SHA256()).hex()


def grouped(fp: str) -> str:
    """'a1b2 c3d4 …': the form shown to people, matching the apps."""
    return " ".join(fp[i : i + 4] for i in range(0, len(fp), 4))


def main() -> int:
    try:
        if config.tls_mode() != "self-signed":
            print("SONARR_ANALYZER_TLS is not 'self-signed': no certificate needed")
            return 0
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    cert_path, _ = ensure_self_signed(config.data_dir(), config.tls_hostnames())
    print(f"🔒 HTTPS certificate: {cert_path}")
    print(f"🔑 SHA-256 fingerprint: {grouped(fingerprint(cert_path))}")
    print(f"   ({fingerprint(cert_path)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
