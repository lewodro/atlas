"""Canonical Atlas model manifests.

A manifest is the single identity of a model release. It lists every weight
file and adapter by SHA-256, commits to the lot with a Merkle root, records
dataset and evaluation commitments, and can be signed by the publisher.

Verification has two independent halves:

* **integrity** - every byte on disk matches the manifest hashes;
* **authorship** - the Ed25519 signature covers the canonical manifest.

Neither half proves that inference used those weights. That is a separate
claim, made by execution receipts and (in future) attestation. Keep the two
ideas apart in code and in documentation.
"""

from __future__ import annotations

import copy
import posixpath
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .canonical import (
    HASH_ALGORITHM,
    PROTOCOL_VERSION,
    artifact_root,
    canonical_bytes,
    hash_and_size,
    sha256_bytes,
    sha256_canonical,
)
from .keys import Keypair, public_record, verify

SCHEMA = "atlas.model-manifest/1"
REQUIRED = (
    "schema", "protocol_version", "model_id", "release", "release_id",
    "base_model", "architecture", "parameters", "quantization",
    "weights", "artifact_root", "license", "locations", "created_at",
    "previous",
)
MAX_ARTIFACTS = 10_000


class ManifestError(ValueError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_relpath(path: str) -> str:
    text = str(path).replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("../") or "/../" in text:
        raise ManifestError(f"artifact path must stay inside the model directory: {path!r}")
    return posixpath.normpath(text)


def entry(root: str | Path, path: str) -> dict[str, Any]:
    """Hash one file, returning the record stored in the manifest."""
    base = Path(root)
    relative = _safe_relpath(path)
    full = base / relative
    if not full.is_file():
        raise ManifestError(f"missing artifact: {relative}")
    digest, size = hash_and_size(full)
    return {"path": relative, "size": size, "sha256": digest}


def entries(root: str | Path, paths: Iterable[str]) -> list[dict[str, Any]]:
    records = [entry(root, path) for path in paths]
    if len(records) > MAX_ARTIFACTS:
        raise ManifestError(f"too many artifacts ({len(records)})")
    seen: set[str] = set()
    for record in records:
        if record["path"] in seen:
            raise ManifestError(f"duplicate artifact path: {record['path']}")
        seen.add(record["path"])
    return sorted(records, key=lambda item: item["path"])


def release_id(model_id: str, release: str, root: str) -> str:
    return "atl-" + sha256_canonical({
        "model_id": model_id, "release": release, "artifact_root": root,
    })[:32]


def _find_sha(records: list[dict], names: Iterable[str]) -> str | None:
    wanted = {name.lower() for name in names}
    for record in records:
        base = record["path"].rsplit("/", 1)[-1].lower()
        if base in wanted:
            return record["sha256"]
    return None


def build(
    directory: str | Path,
    *,
    model_id: str,
    release: str,
    weights: Iterable[str],
    adapters: Iterable[str] = (),
    extras: Iterable[str] = (),
    base_model: dict,
    architecture: str,
    parameters: int,
    quantization: str,
    license: str,
    locations: Iterable[dict] = (),
    dataset_commitment: str | None = None,
    evaluation_commitment: str | None = None,
    created_at: str | None = None,
    previous: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Build an unsigned manifest from real files on disk."""
    weight_records = entries(directory, weights)
    adapter_records = entries(directory, adapters)
    extra_records = entries(directory, extras)
    if not weight_records:
        raise ManifestError("a manifest needs at least one weight file")
    root = artifact_root([*weight_records, *adapter_records, *extra_records])
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "protocol_version": PROTOCOL_VERSION,
        "hash_algorithm": HASH_ALGORITHM,
        "model_id": model_id,
        "release": release,
        "release_id": release_id(model_id, release, root),
        "base_model": dict(base_model),
        "architecture": architecture,
        "parameters": int(parameters),
        "quantization": quantization,
        "tokenizer_sha256": _find_sha(weight_records, ("tokenizer.json", "tokenizer.model")),
        "config_sha256": _find_sha(weight_records, ("config.json",)),
        "weights": weight_records,
        "adapters": adapter_records,
        "extras": extra_records,
        "artifact_root": root,
        "dataset_commitment": dataset_commitment,
        "evaluation_commitment": evaluation_commitment,
        "license": license,
        "locations": [dict(item) for item in locations],
        "publisher": None,
        "created_at": created_at or utc_now(),
        "previous": previous,
    }
    if metadata:
        manifest["metadata"] = dict(metadata)
    validate(manifest)
    return manifest


def signing_payload(manifest: dict) -> bytes:
    """Canonical bytes the publisher signs (the signature itself excluded)."""
    body = copy.deepcopy(manifest)
    body.pop("signature", None)
    return canonical_bytes(body)


def commitment(manifest: dict) -> str:
    """Hash published on-chain; stable for a given signed manifest."""
    return sha256_bytes(signing_payload(manifest))


def model_commitment(manifest: dict) -> str:
    """Identity of the artifact itself, independent of signature and mirrors.

    This is what another chain or registry should compare when deciding
    whether two publications refer to the same model release.
    """
    return sha256_canonical({
        "schema": manifest.get("schema"),
        "model_id": manifest.get("model_id"),
        "release": manifest.get("release"),
        "artifact_root": manifest.get("artifact_root"),
        "base_model": manifest.get("base_model"),
        "dataset_commitment": manifest.get("dataset_commitment"),
        "evaluation_commitment": manifest.get("evaluation_commitment"),
        "license": manifest.get("license"),
        "created_at": manifest.get("created_at"),
        "previous": manifest.get("previous"),
    })


def sign(manifest: dict, keypair: Keypair) -> dict:
    """Return a signed copy. The private key never leaves the caller."""
    signed = copy.deepcopy(manifest)
    signed["publisher"] = public_record(keypair)
    signed["signature"] = None
    signed["signature"] = keypair.signature_b64(signing_payload(signed))
    validate(signed)
    return signed


def validate(manifest: dict) -> None:
    """Structural checks shared by producers and verifiers."""
    if not isinstance(manifest, dict):
        raise ManifestError("manifest must be an object")
    missing = [key for key in REQUIRED if key not in manifest]
    if missing:
        raise ManifestError("missing fields: " + ", ".join(missing))
    if manifest["schema"] != SCHEMA:
        raise ManifestError(f"unsupported schema: {manifest['schema']!r}")
    if manifest["protocol_version"] != PROTOCOL_VERSION:
        raise ManifestError(f"unsupported protocol_version: {manifest['protocol_version']!r}")
    if not isinstance(manifest["parameters"], int) or manifest["parameters"] < 0:
        raise ManifestError("parameters must be a non-negative integer")
    if not isinstance(manifest["locations"], list):
        raise ManifestError("locations must be a list")
    weights = manifest.get("weights")
    adapters = manifest.get("adapters", [])
    extras = manifest.get("extras", [])
    if not isinstance(weights, list) or not weights:
        raise ManifestError("weights must be a non-empty list")
    if not isinstance(adapters, list):
        raise ManifestError("adapters must be a list")
    if not isinstance(extras, list):
        raise ManifestError("extras must be a list")
    seen: set[str] = set()
    for record in [*weights, *adapters, *extras]:
        if not isinstance(record, dict):
            raise ManifestError("artifact records must be objects")
        for key in ("path", "size", "sha256"):
            if key not in record:
                raise ManifestError(f"artifact record missing {key}")
        if _safe_relpath(record["path"]) != record["path"]:
            raise ManifestError(f"non-canonical artifact path: {record['path']}")
        if record["path"] in seen:
            raise ManifestError(f"duplicate artifact path: {record['path']}")
        seen.add(record["path"])
        digest = str(record["sha256"])
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ManifestError(f"invalid sha256 for {record['path']}")
        if not isinstance(record["size"], int) or record["size"] < 0:
            raise ManifestError(f"invalid size for {record['path']}")
    expected = artifact_root([*weights, *adapters, *extras])
    if manifest["artifact_root"] != expected:
        raise ManifestError("artifact_root does not match the artifact records")
    if manifest["release_id"] != release_id(
        manifest["model_id"], manifest["release"], manifest["artifact_root"]
    ):
        raise ManifestError("release_id does not derive from model_id/release/artifact_root")


def verify_signature(manifest: dict, public_key: str | None = None,
                     signature: str | None = None) -> bool:
    publisher = manifest.get("publisher") or {}
    key = public_key or publisher.get("public_key")
    sig = signature or manifest.get("signature")
    if not key or not sig:
        return False
    return verify(key, sig, signing_payload(manifest))


def verify_artifacts(manifest: dict, directory: str | Path) -> dict:
    """Re-hash every artifact from disk. One changed byte is enough to fail."""
    validate(manifest)
    base = Path(directory)
    checked = 0
    for record in [*manifest["weights"], *manifest.get("adapters", []),
                   *manifest.get("extras", [])]:
        full = base / record["path"]
        if not full.is_file():
            return {"ok": False, "reason": f"missing: {record['path']}", "checked": checked}
        digest, size = hash_and_size(full)
        if size != record["size"]:
            return {"ok": False, "reason": f"size mismatch: {record['path']}", "checked": checked}
        if digest != record["sha256"]:
            return {"ok": False, "reason": f"hash mismatch: {record['path']}", "checked": checked}
        checked += 1
    return {
        "ok": True,
        "checked": checked,
        "artifact_root": manifest["artifact_root"],
        "release_id": manifest["release_id"],
    }


def verify_manifest(manifest: dict, directory: str | Path | None = None,
                    require_signature: bool = True) -> dict:
    """Full local verification used by the CLI, SDK and Studio."""
    try:
        validate(manifest)
    except ManifestError as exc:
        return {"ok": False, "reason": str(exc)}
    if require_signature:
        if not manifest.get("publisher") or not manifest.get("signature"):
            return {"ok": False, "reason": "manifest is unsigned"}
        if not verify_signature(manifest):
            return {"ok": False, "reason": "publisher signature is invalid"}
    result: dict[str, Any] = {
        "ok": True,
        "release_id": manifest["release_id"],
        "artifact_root": manifest["artifact_root"],
        "commitment": commitment(manifest),
        "model_commitment": model_commitment(manifest),
        "signed": bool(manifest.get("signature")),
    }
    if directory is not None:
        artifacts = verify_artifacts(manifest, directory)
        result.update(artifacts)
        if not artifacts["ok"]:
            return result
    return result


def load(path: str | Path) -> dict:
    import json
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    validate(data)
    return data


def dump(manifest: dict, path: str | Path) -> Path:
    """Write a human-readable copy. Hashes always use canonical_bytes."""
    import json
    validate(manifest)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target
