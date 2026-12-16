"""Atlas ID: signed, self-contained agent identity documents.

An identity proves two things and nothing more:

* the holder of an Ed25519 key signed this document;
* the document declares a model provenance and a set of services.

It does **not** prove that a later inference used that model. That claim
belongs to execution receipts. Payment addresses are useful only when their
control is proven; a Solana address is bound to the identity key directly, an
Ethereum address carries an EIP-191 signature, and an unproven address is
reported as unproven rather than trusted.

The document embeds a ``did:key`` for the same Ed25519 key so it can be
referenced by systems that already understand that identifier.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .canonical import canonical_bytes, sha256_bytes, sha256_canonical
from .encoding import b58encode, b64decode, b64encode
from .keys import KEY_ALGORITHM, Keypair, key_id, verify as verify_signature
from .paths import protocol_dir

SCHEMA = "atlas.identity/1"
MULTICODEC_ED25519 = b"\xed\x01"


class IdentityError(ValueError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def did_key(public: bytes) -> str:
    return "did:key:z" + b58encode(MULTICODEC_ED25519 + public)


def agent_id_for(public_key: str, created_at: str) -> str:
    return "atlas:agent:" + sha256_canonical({
        "public_key": public_key, "created_at": created_at,
    })[:32]


def payment_statement(agent_id: str, network: str, address: str) -> str:
    return f"{agent_id} controls {address} on {network} for Atlas payments"


def _signing_payload(document: dict) -> bytes:
    body = copy.deepcopy(document)
    body.pop("signature", None)
    return canonical_bytes(body)


def _sign(document: dict, keypair: Keypair) -> dict:
    signed = copy.deepcopy(document)
    signed["signature"] = None
    signed["signature"] = keypair.signature_b64(_signing_payload(signed))
    return signed


def create(keypair: Keypair, display_name: str, *, operator: str | None = None,
           model: dict | None = None, capabilities: list[str] | None = None,
           services: list[dict] | None = None,
           payments: list[dict] | None = None,
           created_at: str | None = None) -> dict:
    if not display_name.strip():
        raise IdentityError("display_name is required")
    created = created_at or utc_now()
    document = {
        "schema": SCHEMA,
        "agent_id": agent_id_for(keypair.public_key, created),
        "did": did_key(keypair.public_bytes),
        "public_key": keypair.public_key,
        "key_id": key_id(keypair.public_bytes),
        "alg": KEY_ALGORITHM,
        "display_name": display_name.strip(),
        "operator": operator,
        "model": dict(model) if model else None,
        "capabilities": sorted({str(item) for item in (capabilities or [])}),
        "services": list(services or []),
        "payments": list(payments or []),
        "created_at": created,
        "updated_at": created,
        "version": 1,
        "previous": None,
    }
    document = _sign(document, keypair)
    validate(document)
    return document


def update(document: dict, keypair: Keypair, **changes) -> dict:
    """Create a new signed version; the agent id and key stay fixed."""
    if not verify_document(document):
        raise IdentityError("refusing to update an invalid identity")
    if document["public_key"] != keypair.public_key:
        raise IdentityError("update must be signed by the identity key")
    updated = copy.deepcopy(document)
    updated["previous"] = sha256_bytes(_signing_payload(document))
    for key in ("display_name", "operator", "model", "capabilities", "services",
                "payments"):
        if key in changes:
            updated[key] = changes[key]
    updated["version"] = int(document.get("version", 1)) + 1
    updated["updated_at"] = utc_now()
    updated = _sign(updated, keypair)
    validate(updated)
    return updated


def add_solana_payment(document: dict, keypair: Keypair) -> dict:
    """Bind the identity key's own Solana address (derived, not merely claimed)."""
    address = keypair.address
    statement = payment_statement(document["agent_id"], "solana", address)
    proof = {
        "type": "ed25519-key",
        "statement": statement,
        "signature": keypair.signature_b64(statement.encode("utf-8")),
    }
    payments = [p for p in document.get("payments", [])
                if not (p.get("network") == "solana" and p.get("address") == address)]
    payments.append({"network": "solana", "asset": "SOL", "address": address,
                     "proof": proof})
    return update(document, keypair, payments=payments)


def add_eip191_payment(document: dict, keypair: Keypair, address: str,
                       signature_hex: str) -> dict:
    statement = payment_statement(document["agent_id"], "ethereum", address)
    proof = {"type": "eip191", "statement": statement, "signature": signature_hex}
    payments = [p for p in document.get("payments", [])
                if not (p.get("network") == "ethereum" and p.get("address") == address)]
    payments.append({"network": "ethereum", "asset": "ETH", "address": address,
                     "proof": proof})
    return update(document, keypair, payments=payments)


def _verify_eip191(address: str, statement: str, signature: str) -> bool:
    cast = shutil.which("cast") or str(Path.home() / ".foundry" / "bin" / "cast")
    if not Path(cast).is_file() and not shutil.which(cast):
        return False
    try:
        result = subprocess.run(
            [cast, "wallet", "verify", "--address", address, statement, signature],
            capture_output=True, text=True, timeout=30,
        )
        return result.returncode == 0
    except Exception:
        return False


def verify_payment(payment: dict, agent_id: str, public_key: str) -> dict:
    network = payment.get("network")
    address = payment.get("address", "")
    proof = payment.get("proof") or {}
    statement = payment_statement(agent_id, network, address)
    if proof.get("statement") != statement:
        return {"ok": False, "reason": "proof statement does not match the address"}
    if proof.get("type") == "ed25519-key":
        if network == "solana" and address != b58encode(b64decode(public_key)):
            return {"ok": False, "reason": "Solana address is not the identity key"}
        if not verify_signature(public_key, proof.get("signature", ""), statement.encode()):
            return {"ok": False, "reason": "invalid Ed25519 payment proof"}
        return {"ok": True, "type": "ed25519-key"}
    if proof.get("type") == "eip191":
        if _verify_eip191(address, statement, proof.get("signature", "")):
            return {"ok": True, "type": "eip191"}
        return {"ok": False, "reason": "EIP-191 proof could not be verified"}
    return {"ok": False, "reason": "unknown or missing proof type"}


def validate(document: dict) -> None:
    required = ("schema", "agent_id", "did", "public_key", "key_id", "alg",
                "display_name", "created_at", "updated_at", "version", "previous")
    missing = [key for key in required if key not in document]
    if missing:
        raise IdentityError("missing fields: " + ", ".join(missing))
    if document["schema"] != SCHEMA:
        raise IdentityError(f"unsupported schema: {document['schema']!r}")
    if document["alg"] != KEY_ALGORITHM:
        raise IdentityError("only Ed25519 identities are supported")
    if not isinstance(document["version"], int) or document["version"] < 1:
        raise IdentityError("version must be a positive integer")
    if document["agent_id"] != agent_id_for(document["public_key"], document["created_at"]):
        raise IdentityError("agent_id does not derive from the key and creation time")
    if document["key_id"] != key_id(b64decode(document["public_key"])):
        raise IdentityError("key_id does not match the public key")
    if document["did"] != did_key(b64decode(document["public_key"])):
        raise IdentityError("did does not match the public key")
    for service in document.get("services", []):
        if not isinstance(service, dict) or not service.get("id"):
            raise IdentityError("each service needs an id")
        price = service.get("price")
        if price is not None and (not isinstance(price.get("amount"), int)
                                  or price["amount"] < 0):
            raise IdentityError("service prices use integer atomic units")
    for payment in document.get("payments", []):
        if not isinstance(payment, dict) or not payment.get("network") \
                or not payment.get("address"):
            raise IdentityError("each payment address needs network and address")


def verify_document(document: dict) -> bool:
    try:
        validate(document)
    except IdentityError:
        return False
    signature = document.get("signature")
    if not signature:
        return False
    return verify_signature(document["public_key"], signature, _signing_payload(document))


def verify(document: dict, require_payment_proofs: bool = False) -> dict:
    try:
        validate(document)
    except IdentityError as exc:
        return {"ok": False, "reason": str(exc)}
    if not verify_document(document):
        return {"ok": False, "reason": "identity signature is invalid"}
    payments = []
    for payment in document.get("payments", []):
        payments.append({"address": payment.get("address"),
                         "network": payment.get("network"),
                         **verify_payment(payment, document["agent_id"],
                                          document["public_key"])})
    if require_payment_proofs and any(not row["ok"] for row in payments):
        return {"ok": False, "reason": "one or more payment proofs failed",
                "payments": payments}
    return {
        "ok": True,
        "agent_id": document["agent_id"],
        "did": document["did"],
        "version": document["version"],
        "signed": True,
        "model": document.get("model"),
        "payments": payments,
        "verified_payments": sum(1 for row in payments if row["ok"]),
    }


def model_reference(manifest: dict) -> dict:
    from .manifest import commitment, model_commitment
    return {
        "release_id": manifest["release_id"],
        "model_commitment": model_commitment(manifest),
        "artifact_root": manifest["artifact_root"],
        "manifest_hash": commitment(manifest),
        "model_id": manifest["model_id"],
        "release": manifest["release"],
    }


# ------------------------------------------------------------------ storage

def agents_dir() -> Path:
    path = protocol_dir() / "registry" / "agents"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(document: dict) -> Path:
    if not verify_document(document):
        raise IdentityError("refusing to save an unverified identity")
    target = agents_dir() / f"{document['agent_id'].split(':')[-1]}.json"
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n",
                      encoding="utf-8")
    return target


def load(agent_id: str) -> dict | None:
    target = agents_dir() / f"{agent_id.split(':')[-1]}.json"
    if not target.is_file():
        return None
    return json.loads(target.read_text(encoding="utf-8"))


def list_agents() -> list[dict]:
    rows = []
    for path in sorted(agents_dir().glob("*.json")):
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return rows
