"""Reader for the tiny on-chain model format (``atlas.tiny-model/1``).

The artifact is a header plus int8 tensors:

    ATLTINY1\\n
    {canonical json header}\\n
    <tensor bytes in header shape order>

Parsing is strict and lossless: ``reencode`` must reproduce the exact input
bytes, otherwise a reconstruction from chain memos is not the artifact that
was signed. Floats only appear as quantization scales, which are written with
12 decimal places and parse back to the same value.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

MAGIC = b"ATLTINY1\n"
SCHEMA = "atlas.tiny-model/1"
ORDER = ("w1", "b1", "w2", "b2")


class TinyModelError(ValueError):
    pass


def _canonical(header: dict) -> bytes:
    return json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load(path: str | Path) -> dict:
    return loads(Path(path).read_bytes())


def loads(raw: bytes) -> dict:
    if not raw.startswith(MAGIC):
        raise TinyModelError("not an atlas tiny model (bad magic)")
    rest = raw[len(MAGIC):]
    newline = rest.index(b"\n")
    header_bytes = rest[:newline]
    payload = rest[newline + 1:]
    try:
        header = json.loads(header_bytes)
    except json.JSONDecodeError as exc:
        raise TinyModelError(f"invalid header: {exc}") from exc
    if header.get("schema") != SCHEMA:
        raise TinyModelError(f"unsupported schema: {header.get('schema')!r}")
    shapes = header.get("shapes") or {}
    scales = header.get("scales") or {}
    offset = 0
    arrays = {}
    for name in ORDER:
        if name not in shapes or name not in scales:
            raise TinyModelError(f"header is missing {name}")
        count = 1
        for dimension in shapes[name]:
            count *= int(dimension)
        end = offset + count
        if end > len(payload):
            raise TinyModelError(f"truncated tensor {name}")
        values = list(struct.unpack(f"{count}b", payload[offset:end]))
        arrays[name] = {
            "shape": [int(dimension) for dimension in shapes[name]],
            "scale": float(scales[name]),
            "values": values,
        }
        offset = end
    if offset != len(payload):
        raise TinyModelError(f"trailing bytes: {len(payload) - offset}")
    return {"header": header, "header_bytes": header_bytes, "tensors": arrays,
            "raw": raw, "sha256": hashlib.sha256(raw).hexdigest()}


def reencode(model: dict) -> bytes:
    """Rebuild the exact artifact from parsed fields."""
    payload = b""
    for name in ORDER:
        tensor = model["tensors"][name]
        payload += struct.pack(f"{len(tensor['values'])}b", *tensor["values"])
    return MAGIC + _canonical(model["header"]) + b"\n" + payload


def _project(vector: list[float], matrix: dict, bias: dict) -> list[float]:
    """``vector @ matrix + bias`` for a matrix stored as ``[in, out]``.

    This is the layout the training script produced: ``x @ w1``, so the weight
    rows correspond to inputs and the columns to outputs.
    """
    inputs, outputs = matrix["shape"]
    scale = matrix["scale"]
    values = matrix["values"]
    out = [bias["values"][index] * bias["scale"] for index in range(outputs)]
    for row in range(inputs):
        value = vector[row]
        if value:
            base = row * outputs
            for column in range(outputs):
                out[column] += values[base + column] * scale * value
    return out


def predict(model: dict, bits: list[int]) -> dict:
    """Run the network on 0/1 inputs. Returns logits and the chosen class."""
    header = model["header"]
    if len(bits) != int(header["input"]):
        raise TinyModelError(
            f"expected {header['input']} input bits, got {len(bits)}"
        )
    x = [1.0 if bit else -1.0 for bit in bits]
    hidden = _project(x, model["tensors"]["w1"], model["tensors"]["b1"])
    hidden = [value if value > 0 else 0.0 for value in hidden]
    logits = _project(hidden, model["tensors"]["w2"], model["tensors"]["b2"])
    return {"label": max(range(len(logits)), key=lambda index: logits[index]),
            "logits": [round(value, 6) for value in logits]}


def xor_label(bits: list[int], stride: int = 8, count: int = 4) -> int:
    """The task this artifact was trained on, for a reproducible check."""
    return sum(bits[index * stride] for index in range(count)) % 2
