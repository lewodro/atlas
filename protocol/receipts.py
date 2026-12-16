"""Signed execution receipts.

A receipt is a claim: "this agent ran this model on this input and produced
this output". It commits to **hashes only**. Prompts, completions, tool
arguments and tool results never appear in a receipt, only their SHA-256
digests, so a receipt can be published, logged or attached to an invoice
without leaking what was asked or answered.

Trust model, stated plainly:

* The receipt is *self-signed* by the key that ran the work. It proves the
  holder of that key made this statement, and that the hashed bytes have not
  changed since. It does **not** prove the work was done, that the model was
  actually loaded, or that inference happened on any particular hardware.
* Tying a receipt to a model is a hash comparison: the receipt's
  ``model_commitment``/``manifest_hash``/``artifact_root`` must equal a
  verified manifest's. That proves *which weights the claim is about*, not
  that those weights were used.
* A stronger claim needs independent attestation (hardware quotes, TEEs,
  challenge-response or optimistic verification with stakes). Those are
  separate mechanisms and are not claimed here.

Verification is entirely local and needs no Atlas server.
"""

from __future__ import annotations

import hashlib
import json
import platform
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

from .canonical import canonical_bytes, sha256_bytes
from .keys import Keypair, verify, verify_address
from .manifest import commitment, model_commitment

SCHEMA = "atlas.execution-receipt/1"


class ReceiptError(ValueError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hash_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def hash_value(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return sha256_bytes(value)
    if isinstance(value, str):
        return sha256_bytes(value.encode("utf-8"))
    return sha256_bytes(canonical_bytes(value))


def _version() -> str:
    try:
        from version import __version__  # type: ignore
        return str(__version__)
    except Exception:
        return "unknown"


def build(*, model: dict, keypair: Keypair, input_hash: str,
          output_hash: str | None = None, tool_calls: list[dict] | None = None,
          status: str = "ok", error: str | None = None,
          started_at: str | None = None, finished_at: str | None = None,
          agent_id: str | None = None, metadata: dict | None = None,
          nonce: str | None = None) -> dict:
    """Assemble an unsigned receipt. Inputs are hashes, never content."""
    if status not in ("ok", "error", "partial"):
        raise ReceiptError("status must be ok, error or partial")
    if status == "ok" and not output_hash:
        raise ReceiptError("a successful receipt needs an output hash")
    if status == "error" and not error:
        raise ReceiptError("an error receipt needs an error message")
    for name, value in (("input_hash", input_hash), ("output_hash", output_hash)):
        if value is None:
            continue
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ReceiptError(f"{name} must be a lowercase hex SHA-256")
    calls = []
    for call in tool_calls or []:
        record = {"name": call.get("name")}
        if not record["name"]:
            raise ReceiptError("a tool call needs a name")
        for field in ("arguments_hash", "result_hash"):
            value = call.get(field)
            if value is not None:
                if len(value) != 64 or any(
                    char not in "0123456789abcdef" for char in value
                ):
                    raise ReceiptError(f"{field} must be a lowercase hex SHA-256")
                record[field] = value
        record["status"] = call.get("status", "ok")
        calls.append(record)
    body = {
        "schema": SCHEMA,
        "receipt_id": "atlr-" + secrets.token_hex(12),
        "nonce": nonce or secrets.token_hex(16),
        "created_at": utc_now(),
        "agent": {"id": agent_id, "address": keypair.address,
                  "key_id": keypair.key_id, "public_key": keypair.public_key},
        "model": {
            "release_id": model.get("release_id"),
            "base_model": (model.get("base_model") or {}).get("id"),
            "model_commitment": model_commitment(model),
            "manifest_hash": commitment(model),
            "artifact_root": model.get("artifact_root"),
        },
        "execution": {
            "started_at": started_at,
            "finished_at": finished_at or utc_now(),
            "status": status,
            "error": error,
            "input_sha256": input_hash,
            "output_sha256": output_hash,
            "tool_calls": calls,
        },
        "environment": {
            "atlas_version": _version(),
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
        },
        "attestation": {
            "kind": "self-signed",
            "proves": "The holder of this key made this statement about these hashes.",
            "does_not_prove": "That the work was performed, or that these weights were loaded.",
        },
    }
    if metadata:
        body["metadata"] = dict(metadata)
    return body


def signing_payload(receipt: dict) -> bytes:
    body = {key: value for key, value in receipt.items() if key != "signature"}
    return canonical_bytes(body)


def sign(receipt: dict, keypair: Keypair) -> dict:
    signed = dict(receipt)
    signed.pop("signature", None)
    signed["signature"] = {
        "alg": "ed25519",
        "public_key": keypair.public_key,
        "address": keypair.address,
        "value": keypair.signature_b64(signing_payload(signed)),
    }
    return signed


def verify_receipt(receipt: dict, model: dict | None = None) -> dict:
    """Check structure, signature and (optionally) model binding."""
    try:
        if receipt.get("schema") != SCHEMA:
            raise ReceiptError(f"unsupported schema: {receipt.get('schema')!r}")
        signature = receipt.get("signature") or {}
        if signature.get("alg") != "ed25519" or not signature.get("value"):
            raise ReceiptError("receipt is not signed")
        agent = receipt.get("agent") or {}
        if signature.get("public_key") != agent.get("public_key"):
            raise ReceiptError("signature key does not match the recorded agent")
        if not verify(signature["public_key"], signature["value"],
                      signing_payload(receipt)):
            raise ReceiptError("signature is invalid")
        execution = receipt.get("execution") or {}
        if execution.get("status") not in ("ok", "error", "partial"):
            raise ReceiptError("unknown execution status")
        if execution.get("status") == "ok" and not execution.get("output_sha256"):
            raise ReceiptError("successful receipt has no output hash")
        for field in ("input_sha256", "output_sha256"):
            value = execution.get(field)
            if value is not None and (len(value) != 64 or any(
                char not in "0123456789abcdef" for char in value
            )):
                raise ReceiptError(f"{field} is not a SHA-256")
    except ReceiptError as exc:
        return {"ok": False, "reason": str(exc)}
    result = {
        "ok": True,
        "receipt_id": receipt.get("receipt_id"),
        "agent": agent.get("address"),
        "status": execution.get("status"),
        "input_sha256": execution.get("input_sha256"),
        "output_sha256": execution.get("output_sha256"),
        "model_commitment": (receipt.get("model") or {}).get("model_commitment"),
        "attestation": (receipt.get("attestation") or {}).get("kind"),
    }
    if model is not None:
        expected = {
            "release_id": model.get("release_id"),
            "model_commitment": model_commitment(model),
            "manifest_hash": commitment(model),
            "artifact_root": model.get("artifact_root"),
        }
        recorded = receipt.get("model") or {}
        mismatched = [key for key, value in expected.items()
                      if recorded.get(key) != value]
        result["matches_manifest"] = not mismatched
        if mismatched:
            result["ok"] = False
            result["reason"] = "receipt is about a different model: " + ", ".join(mismatched)
    return result


def to_json(receipt: dict) -> str:
    return json.dumps(receipt, indent=2, sort_keys=True) + "\n"


def load(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ReceiptError("a receipt must be a JSON object")
    return data
