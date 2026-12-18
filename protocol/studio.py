"""Read-only views over protocol state for the Studio workspace and doctor.

Everything here is derived from real local state: the registry directory, the
invoice database, saved receipts, key files and optional chain RPCs. Nothing
is fabricated, and no private key material is ever returned. If a source is
missing the section says so rather than showing sample data.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from . import paths


def _key_summary(path: Path) -> dict:
    record = {"name": path.stem, "file": str(path), "ok": True}
    try:
        mode = path.stat().st_mode & 0o777
        record["mode"] = oct(mode)
        if mode & 0o077:
            record["ok"] = False
            record["problem"] = f"permissions {oct(mode)} allow group/other access"
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        public = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        from .encoding import b58encode
        record["address"] = b58encode(public)
    except PermissionError:
        record["ok"] = False
        record["problem"] = "unreadable (permissions)"
    except Exception as exc:  # noqa: BLE001 - report, never crash the page
        record["ok"] = False
        record["problem"] = type(exc).__name__
    return record


def keys() -> list[dict]:
    directory = paths.key_dir()
    return [_key_summary(path) for path in sorted(directory.glob("*.pem"))]


def _manifest_summary(document: dict) -> dict:
    from .manifest import verify_manifest
    checked = verify_manifest(document, require_signature=False)
    return {
        "release_id": document.get("release_id"),
        "model_id": document.get("model_id"),
        "release": document.get("release"),
        "license": document.get("license"),
        "base_model": (document.get("base_model") or {}).get("id"),
        "architecture": document.get("architecture"),
        "parameters": document.get("parameters"),
        "quantization": document.get("quantization"),
        "artifact_root": document.get("artifact_root"),
        "created_at": document.get("created_at"),
        "signed": bool(document.get("signature")),
        "signature_valid": checked.get("ok") if document.get("signature") else None,
        "weights": len(document.get("weights") or []),
        "adapters": len(document.get("adapters") or []),
        "extras": len(document.get("extras") or []),
    }


def manifests() -> list[dict]:
    from .registry import Registry
    rows = []
    for document in Registry().manifests():
        try:
            rows.append(_manifest_summary(document))
        except Exception as exc:  # noqa: BLE001
            rows.append({"release_id": document.get("release_id"),
                         "error": type(exc).__name__})
    return rows


def publications() -> list[dict]:
    from .registry import Registry
    rows = Registry().publications()
    keep = ("chain", "network", "release_id", "tx", "status", "publisher",
            "manifest_hash", "model_commitment", "artifact_root", "created_at")
    return [{key: row.get(key) for key in keep if key in row} for row in rows]


def invoices(limit: int = 50) -> list[dict]:
    if not paths.payments_db().is_file():
        return []
    from .payments.store import InvoiceStore
    store = InvoiceStore(paths.payments_db())
    return [invoice.record() for invoice in store.list(limit=limit)]


def receipts() -> list[dict]:
    rows = []
    for path in sorted(paths.receipts_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows.append({
                "file": path.name,
                "receipt_id": data.get("receipt_id"),
                "created_at": data.get("created_at"),
                "status": (data.get("execution") or {}).get("status"),
                "model_commitment": (data.get("model") or {}).get("model_commitment"),
                "input_sha256": (data.get("execution") or {}).get("input_sha256"),
                "output_sha256": (data.get("execution") or {}).get("output_sha256"),
                "signed": bool(data.get("signature")),
            })
        except (OSError, json.JSONDecodeError):
            rows.append({"file": path.name, "error": "unreadable"})
    return rows


def _check(name: str, status: str, detail: str) -> dict:
    return {"name": name, "status": status, "detail": detail}


def doctor(chain: str | None = None, network: str | None = None,
           rpc_url: str | None = None) -> dict:
    """Environment checks. Warnings do not fail; broken invariants do."""
    checks: list[dict] = []

    root = paths.protocol_dir()
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix=".doctor-", delete=True):
            pass
        checks.append(_check("protocol dir", "ok", f"writable: {root}"))
    except OSError as exc:
        checks.append(_check("protocol dir", "fail", f"{root}: {exc}"))

    for module in ("cryptography", "certifi"):
        try:
            __import__(module)
            checks.append(_check(f"dependency {module}", "ok", "importable"))
        except ImportError:
            checks.append(_check(f"dependency {module}", "fail", "not installed"))

    key_rows = keys()
    for row in key_rows:
        checks.append(_check(
            f"key {row['name']}",
            "ok" if row["ok"] else "fail",
            row.get("address") or row.get("problem", "unknown"),
        ))
    if not key_rows:
        checks.append(_check("keys", "warn", "no publisher keys yet (atlas model keygen)"))

    manifest_rows = manifests()
    bad = [row for row in manifest_rows if row.get("signature_valid") is False]
    checks.append(_check(
        "manifests", "fail" if bad else "ok",
        f"{len(manifest_rows)} manifest(s)"
        + (f", {len(bad)} with invalid signatures" if bad else ""),
    ))

    publication_rows = publications()
    checks.append(_check("publications", "ok" if publication_rows else "warn",
                         f"{len(publication_rows)} publication record(s)"))

    invoice_rows = invoices()
    open_count = sum(1 for row in invoice_rows if row["status"] in ("open", "paid", "working"))
    checks.append(_check("payments", "ok" if paths.payments_db().is_file() else "warn",
                         f"{len(invoice_rows)} invoice(s), {open_count} active"))

    receipt_rows = receipts()
    checks.append(_check("receipts", "ok" if receipt_rows else "warn",
                         f"{len(receipt_rows)} saved receipt(s)"))

    free = shutil.disk_usage(root).free / (1024 ** 3)
    checks.append(_check("disk", "ok" if free > 1 else "warn", f"{free:.1f} GiB free"))

    if chain:
        checks.append(_probe_chain(chain, network, rpc_url))

    ok = not any(check["status"] == "fail" for check in checks)
    return {"ok": ok, "protocol_dir": str(root), "checks": checks}


def _probe_chain(chain: str, network: str | None, rpc_url: str | None) -> dict:
    try:
        if chain == "solana":
            from .chains.solana import rpc_for
            rpc = rpc_for(network or "localnet", rpc_url)
            genesis = rpc.call("getGenesisHash")
            return _check("solana rpc", "ok", f"genesis {genesis}")
        if chain == "ethereum":
            from .chains.ethereum import rpc as evm_rpc
            url = rpc_url or os.getenv("ATLAS_EVM_RPC") or "http://127.0.0.1:8545"
            chain_id = int(evm_rpc(url, "eth_chainId", []), 16)
            return _check("ethereum rpc", "ok", f"chain id {chain_id} at {url}")
        if chain == "bitcoin":
            from .chains.bitcoin import rpc_for
            rpc = rpc_for(network or "regtest", rpc_url)
            info = rpc.call("getblockchaininfo", [])
            return _check("bitcoin rpc", "ok",
                          f"chain {info.get('chain')}, height {info.get('blocks')}")
        return _check(f"{chain} rpc", "warn", "unknown chain; choose solana, ethereum or bitcoin")
    except Exception as exc:  # noqa: BLE001 - connectivity is a warning
        return _check(f"{chain} rpc", "warn", f"unreachable: {exc}")


def overview() -> dict:
    """Everything the Studio page renders, from real backend state."""
    return {
        "protocol_dir": str(paths.protocol_dir()),
        "keys": keys(),
        "manifests": manifests(),
        "publications": publications(),
        "invoices": invoices(),
        "receipts": receipts(),
        "doctor": doctor(),
        "fixtures": False,
        "source": "live local protocol state",
    }
