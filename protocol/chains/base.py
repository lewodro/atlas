"""Shared vocabulary for chain adapters.

A publication record is evidence, not a promise. ``status`` reflects what a
node actually reported at the time it was observed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ChainError(RuntimeError):
    """A chain operation failed; the message is safe to show to an operator."""


class NetworkRefused(ChainError):
    """A mainnet or unsupported operation was attempted without approval."""


@dataclass
class Publication:
    chain: str
    network: str
    release_id: str
    model_commitment: str
    manifest_hash: str
    artifact_root: str
    publisher: str
    tx: str
    explorer: str | None = None
    status: str = "submitted"
    slot: int | None = None
    created_at: str | None = None
    memo: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def record(self) -> dict:
        return {
            "chain": self.chain,
            "network": self.network,
            "release_id": self.release_id,
            "model_commitment": self.model_commitment,
            "manifest_hash": self.manifest_hash,
            "artifact_root": self.artifact_root,
            "publisher": self.publisher,
            "tx": self.tx,
            "explorer": self.explorer,
            "status": self.status,
            "slot": self.slot,
            "created_at": self.created_at,
            "memo": self.memo,
            "extra": self.extra,
        }
