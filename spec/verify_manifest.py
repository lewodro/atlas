#!/usr/bin/env python3
"""Independent Atlas manifest verifier.

This file deliberately imports nothing from Atlas. It needs only the Python
standard library and ``cryptography``, and it re-implements the canonical
encoding and hashing rules from the specification. If an independent party
cannot reproduce Atlas's hashes with code like this, the protocol is not
interoperable.

    python spec/verify_manifest.json docs/evidence/genesis-0.1-manifest.json \
        --directory ~/devAI/atlas-training/releases/genesis-0.1

Exit code 0 means every check that was requested passed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def canonical_bytes(value) -> bytes:
    """UTF-8 JSON, sorted keys, no whitespace, no floats."""
    def check(item):
        if isinstance(item, float):
            raise ValueError("floats are not allowed in canonical Atlas data")
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValueError("object keys must be strings")
                check(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                check(child)
    check(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _leaf(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def merkle_root(items) -> str:
    """RFC 6962: odd nodes are promoted, never duplicated."""
    level = [_leaf(item) for item in items]
    if not level:
        return sha256(b"atlas-empty-merkle-v1")
    while len(level) > 1:
        nxt = [_node(level[i], level[i + 1]) for i in range(0, len(level) - 1, 2)]
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    return level[0].hex()


def artifact_root(manifest: dict) -> str:
    records = [*manifest.get("weights", []), *manifest.get("adapters", []),
               *manifest.get("extras", [])]
    ordered = sorted(
        ({"path": str(r["path"]), "size": int(r["size"]), "sha256": str(r["sha256"])}
         for r in records),
        key=lambda item: item["path"],
    )
    return merkle_root(canonical_bytes(item) for item in ordered)


def signing_payload(manifest: dict) -> bytes:
    body = {key: value for key, value in manifest.items() if key != "signature"}
    return canonical_bytes(body)


def model_commitment(manifest: dict) -> str:
    return sha256(canonical_bytes({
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
    }))


def release_id(manifest: dict) -> str:
    digest = sha256(canonical_bytes({
        "model_id": manifest.get("model_id"),
        "release": manifest.get("release"),
        "artifact_root": manifest.get("artifact_root"),
    }))
    return "atl-" + digest[:32]


def verify_manifest(manifest: dict, directory: Path | None) -> dict:
    problems = []
    publisher = manifest.get("publisher") or {}
    signature = manifest.get("signature")
    if not publisher.get("public_key") or not signature:
        problems.append("manifest is unsigned")
    else:
        key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(publisher["public_key"]))
        try:
            key.verify(base64.b64decode(signature), signing_payload(manifest))
        except InvalidSignature:
            problems.append("publisher signature is invalid")

    if manifest.get("artifact_root") != artifact_root(manifest):
        problems.append("artifact_root does not match the artifact records")
    if manifest.get("release_id") != release_id(manifest):
        problems.append("release_id does not derive from model_id/release/artifact_root")

    checked = 0
    if directory is not None:
        for record in [*manifest.get("weights", []), *manifest.get("adapters", []),
                       *manifest.get("extras", [])]:
            target = directory / record["path"]
            if not target.is_file():
                problems.append(f"missing: {record['path']}")
                continue
            data = target.read_bytes()
            if len(data) != record["size"]:
                problems.append(f"size mismatch: {record['path']}")
            elif sha256(data) != record["sha256"]:
                problems.append(f"hash mismatch: {record['path']}")
            else:
                checked += 1

    return {
        "ok": not problems,
        "release_id": manifest.get("release_id"),
        "artifact_root": manifest.get("artifact_root"),
        "model_commitment": model_commitment(manifest),
        "manifest_hash": sha256(signing_payload(manifest)),
        "files_checked": checked,
        "problems": problems,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest")
    parser.add_argument("--directory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    result = verify_manifest(
        manifest,
        Path(args.directory).expanduser() if args.directory else None,
    )
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    elif result["ok"]:
        print("verified independently")
        for key in ("release_id", "artifact_root", "model_commitment",
                    "manifest_hash", "files_checked"):
            print(f"  {key}: {result[key]}")
    else:
        print("FAILED")
        for problem in result["problems"]:
            print(f"  {problem}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
