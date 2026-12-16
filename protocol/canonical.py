"""Canonical serialization and deterministic hashing for Atlas artifacts.

The wire format is deliberately boring so that independent implementations in
any language can reproduce every byte:

* UTF-8 encoded JSON
* object keys sorted by Unicode code point
* no insignificant whitespace (``separators=(",", ":")``)
* only null, booleans, integers, strings, arrays and objects
* floating point numbers are rejected: model metadata must never depend on
  the platform's float formatting

Hashes are SHA-256. Files are hashed as a stream so a multi-gigabyte
checkpoint never has to fit in memory.

Merkle trees are RFC 6962 style: a leaf is ``SHA256(0x00 || data)``, an
internal node is ``SHA256(0x01 || left || right)``, and an odd node is
promoted unchanged instead of being duplicated. The empty tree has a fixed
domain-separated root. Both the root and inclusion proofs are stable across
implementations.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

PROTOCOL_VERSION = "atlas-model/1"
HASH_ALGORITHM = "sha256"
CHUNK_SIZE = 1024 * 1024

EMPTY_MERKLE_ROOT = hashlib.sha256(b"atlas-empty-merkle-v1").hexdigest()
_LEAF_PREFIX = b"\x00"
_NODE_PREFIX = b"\x01"


class CanonicalError(ValueError):
    """Raised when a value cannot be serialized deterministically."""


def _check(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, bool) or isinstance(value, str):
        return
    if isinstance(value, int):
        # JSON numbers beyond 2**53 cannot round-trip through every runtime.
        if value < -(2**53) or value > 2**53:
            raise CanonicalError(f"{path}: integer outside the safe JSON range")
        return
    if isinstance(value, float):
        raise CanonicalError(f"{path}: floats are not allowed; use an integer or string")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError(f"{path}: object keys must be strings")
            _check(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check(item, f"{path}[{index}]")
        return
    raise CanonicalError(f"{path}: unsupported type {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    """The one serialization used for every Atlas signature and hash."""
    _check(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_text(value: Any) -> str:
    return canonical_bytes(value).decode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_canonical(value: Any) -> str:
    """Hash the canonical JSON form of a value."""
    return sha256_bytes(canonical_bytes(value))


def sha256_file(path: str | Path, chunk_size: int = CHUNK_SIZE) -> str:
    """Stream a file through SHA-256 in bounded memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def hash_and_size(path: str | Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(CHUNK_SIZE)
            if not block:
                break
            size += len(block)
            digest.update(block)
    return digest.hexdigest(), size


def _leaf(data: bytes) -> bytes:
    return hashlib.sha256(_LEAF_PREFIX + data).digest()


def _parent(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(_NODE_PREFIX + left + right).digest()


def _next_level(level: Sequence[bytes]) -> list[bytes]:
    out: list[bytes] = []
    for index in range(0, len(level) - 1, 2):
        out.append(_parent(level[index], level[index + 1]))
    if len(level) % 2:
        out.append(level[-1])
    return out


def merkle_root(leaves: Iterable[bytes]) -> str:
    """Deterministic root over an ordered list of byte strings."""
    level = [_leaf(item) for item in leaves]
    if not level:
        return EMPTY_MERKLE_ROOT
    while len(level) > 1:
        level = _next_level(level)
    return level[0].hex()


def merkle_proof(leaves: Iterable[bytes], index: int) -> list[dict[str, str]]:
    """Inclusion proof: a list of ``{"side": "left"|"right", "hash": hex}``.

    ``side`` names the position of the sibling relative to the node being
    proven. Promoted nodes (odd count) produce no step.
    """
    level = [_leaf(item) for item in leaves]
    if not level:
        raise IndexError("empty tree")
    if index < 0 or index >= len(level):
        raise IndexError("leaf index out of range")
    proof: list[dict[str, str]] = []
    while len(level) > 1:
        if len(level) % 2 and index == len(level) - 1:
            index = len(level) // 2
            level = _next_level(level)
            continue
        sibling = index ^ 1
        proof.append({
            "side": "right" if index % 2 == 0 else "left",
            "hash": level[sibling].hex(),
        })
        index //= 2
        level = _next_level(level)
    return proof


def verify_merkle_proof(leaf: bytes, proof: list[dict[str, str]], root: str) -> bool:
    node = _leaf(leaf)
    for step in proof:
        side = step.get("side")
        try:
            sibling = bytes.fromhex(step.get("hash", ""))
        except ValueError:
            return False
        if len(sibling) != 32:
            return False
        if side == "left":
            node = _parent(sibling, node)
        elif side == "right":
            node = _parent(node, sibling)
        else:
            return False
    return node.hex() == root


def artifact_root(entries: Iterable[dict]) -> str:
    """Merkle root over canonical artifact records, ordered by path."""
    ordered = sorted(
        ({"path": str(e["path"]), "size": int(e["size"]), "sha256": str(e["sha256"])}
         for e in entries),
        key=lambda item: item["path"],
    )
    return merkle_root(canonical_bytes(item) for item in ordered)
