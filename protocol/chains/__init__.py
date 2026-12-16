"""Chain adapters, loaded lazily so a missing dependency never breaks Atlas."""

from __future__ import annotations

from .base import ChainError, NetworkRefused, Publication

SUPPORTED = ("solana", "ethereum", "bitcoin")


def get_adapter(name: str):
    name = (name or "").lower()
    if name == "solana":
        from . import solana
        return solana.SolanaAdapter()
    if name == "ethereum":
        from . import ethereum
        return ethereum.EthereumAdapter()
    if name == "bitcoin":
        from . import bitcoin
        return bitcoin.BitcoinAdapter()
    raise ChainError(f"unsupported chain: {name!r}; choose one of {', '.join(SUPPORTED)}")


__all__ = ["ChainError", "NetworkRefused", "Publication", "SUPPORTED", "get_adapter"]
