"""Encoding helpers shared by the chain adapters.

Base58 is Bitcoin's alphabet, reused by Solana for addresses and signatures.
It is implemented here (rather than pulled from a chain SDK) so the protocol
package stays dependency-free apart from Ed25519.
"""

from __future__ import annotations

import base64

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {char: value for value, char in enumerate(_ALPHABET)}


def b58encode(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("b58encode expects bytes")
    number = int.from_bytes(data, "big")
    encoded = []
    while number:
        number, remainder = divmod(number, 58)
        encoded.append(_ALPHABET[remainder])
    padding = 0
    for byte in data:
        if byte:
            break
        padding += 1
    return "1" * padding + "".join(reversed(encoded))


def b58decode(text: str) -> bytes:
    if not isinstance(text, str):
        raise TypeError("b58decode expects str")
    number = 0
    for char in text:
        if char not in _INDEX:
            raise ValueError(f"invalid base58 character: {char!r}")
        number = number * 58 + _INDEX[char]
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    padding = 0
    for char in text:
        if char != "1":
            break
        padding += 1
    return b"\x00" * padding + body


def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)
