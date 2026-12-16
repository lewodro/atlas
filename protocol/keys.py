"""Ed25519 keys for manifests, identities, receipts and Solana transactions.

Private keys live outside the repository under ``<data>/protocol/keys`` with
mode 0600. They are never printed, logged, sent to a model, or included in a
manifest. Signing code takes a ``Keypair``; reasoning code never sees one.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .encoding import b58encode, b64decode, b64encode

KEY_ALGORITHM = "ed25519"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def key_dir() -> Path:
    """Key directory: ATLAS_KEY_DIR, else <ATLAS protocol>/keys."""
    explicit = os.getenv("ATLAS_KEY_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    try:
        from .paths import key_dir as protocol_key_dir
        return protocol_key_dir()
    except Exception:
        return Path.home() / ".atlas" / "protocol" / "keys"


def key_id(public: bytes) -> str:
    """Stable, short identifier derived only from the public key."""
    return "atlas:key:" + b58encode(hashlib.sha256(public).digest()[:16])


@dataclass(frozen=True)
class Keypair:
    private_key: Ed25519PrivateKey

    @property
    def public_bytes(self) -> bytes:
        return self.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    @property
    def public_key(self) -> str:
        return b64encode(self.public_bytes)

    @property
    def address(self) -> str:
        """Solana-style base58 address (also a compact key fingerprint)."""
        return b58encode(self.public_bytes)

    @property
    def key_id(self) -> str:
        return key_id(self.public_bytes)

    def sign(self, data: bytes) -> bytes:
        return self.private_key.sign(data)

    def signature_b64(self, data: bytes) -> str:
        return b64encode(self.sign(data))

    def save(self, name: str = "publisher", directory: Path | None = None) -> Path:
        if not _NAME.match(name):
            raise ValueError("key name must be lowercase letters, digits, - or _")
        target = (directory or key_dir()).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(target, 0o700)
        except OSError:
            pass
        path = target / f"{name}.pem"
        if path.exists():
            raise FileExistsError(f"refusing to overwrite existing key: {path}")
        pem = self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(pem)
        return path

    @classmethod
    def generate(cls) -> "Keypair":
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def load(cls, name: str = "publisher", directory: Path | None = None) -> "Keypair":
        if not _NAME.match(name):
            raise ValueError("invalid key name")
        path = (directory or key_dir()).expanduser() / f"{name}.pem"
        if not path.exists():
            raise FileNotFoundError(
                f"no key named {name!r} at {path}; run `atlas agent create` or "
                f"`atlas model keygen --name {name}`"
            )
        if path.stat().st_mode & 0o077:
            raise PermissionError(f"private key {path} is readable by others; chmod 600 it")
        return cls(serialization.load_pem_private_key(path.read_bytes(), password=None))


def load_public(public_b64: str) -> Ed25519PublicKey:
    raw = b64decode(public_b64)
    if len(raw) != 32:
        raise ValueError("an Ed25519 public key is 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def verify(public_b64: str, signature_b64: str, data: bytes) -> bool:
    try:
        load_public(public_b64).verify(b64decode(signature_b64), data)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def verify_address(address_b58: str, signature_b64: str, data: bytes) -> bool:
    """Verify a signature against a Solana-style base58 address."""
    try:
        from .encoding import b58decode
        return verify(b64encode(b58decode(address_b58)), signature_b64, data)
    except (ValueError, TypeError):
        return False


def public_record(keypair: Keypair) -> dict:
    return {
        "alg": KEY_ALGORITHM,
        "public_key": keypair.public_key,
        "key_id": keypair.key_id,
    }
