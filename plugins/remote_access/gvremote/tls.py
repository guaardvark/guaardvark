"""The certificate the phone proxy shows on the home network.

Made here on first use and kept: a P-256 key (mode 0600) and a self-signed
certificate, both in the data folder. No authority vouches for it; a phone
trusts it because the pairing QR carries its SHA-256 fingerprint, read off the
machine's own screen, and the app accepts exactly that certificate for the
machine's home-network addresses. Deleting the two files makes a new
certificate, after which every paired phone has to scan a new code.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import os
import ssl
from pathlib import Path

from . import config, netinfo

_YEARS = 20


def _paths(cfg: config.Config) -> tuple[Path, Path]:
    return cfg.data_dir / "tls" / "cert.pem", cfg.data_dir / "tls" / "key.pem"


def _create(cert_path: Path, key_path: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Guaardvark Remote Access ({netinfo.machine_name()})"[:64])])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365 * _YEARS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(cert_path.parent, 0o700)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def fingerprint(cert_path: Path) -> str:
    """SHA-256 of the certificate (DER), base64url without padding: the form the QR and the app use."""
    der = ssl.PEM_cert_to_DER_cert(cert_path.read_text(encoding="ascii"))
    return base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode("ascii").rstrip("=")


def ensure(cfg: config.Config) -> tuple[ssl.SSLContext, str]:
    """The server-side TLS context and the certificate's fingerprint, creating both files if missing."""
    cert_path, key_path = _paths(cfg)
    if not (cert_path.is_file() and key_path.is_file()):
        config.ensure_data_dir(cfg)
        _create(cert_path, key_path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx, fingerprint(cert_path)
