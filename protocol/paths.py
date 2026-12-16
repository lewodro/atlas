"""Filesystem locations used by the Atlas protocol layer.

Protocol state is user data, never repository content:

    <ATLAS data>/protocol/keys/          Ed25519 private keys (0600)
    <ATLAS data>/protocol/cas/           content-addressed artifacts
    <ATLAS data>/protocol/registry/      manifests and publication records
    <ATLAS data>/protocol/payments.db    invoices and settlements
    <ATLAS data>/protocol/receipts/      signed execution receipts

``ATLAS_PROTOCOL_DIR`` moves all of it, which is what the test suite and a
throw-away development session use.
"""

from __future__ import annotations

import os
from pathlib import Path


def protocol_dir() -> Path:
    explicit = os.getenv("ATLAS_PROTOCOL_DIR", "").strip()
    if explicit:
        root = Path(explicit).expanduser()
    else:
        try:
            import config
            root = Path(config.ROOT_DATA) / "protocol"
        except Exception:
            root = Path.home() / ".atlas" / "protocol"
    root.mkdir(parents=True, exist_ok=True)
    return root


def key_dir() -> Path:
    explicit = os.getenv("ATLAS_KEY_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    path = protocol_dir() / "keys"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cas_dir() -> Path:
    return protocol_dir() / "cas"


def registry_dir() -> Path:
    path = protocol_dir() / "registry"
    path.mkdir(parents=True, exist_ok=True)
    return path


def receipts_dir() -> Path:
    path = protocol_dir() / "receipts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def payments_db() -> Path:
    return protocol_dir() / "payments.db"
