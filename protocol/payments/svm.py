"""Minimal Solana transaction codec used by x402 settlement.

Supports legacy and v0 transactions without address-table lookups. A
transaction with lookups is rejected explicitly rather than half-decoded: a
payment verifier must never guess which account an instruction touches.

Nothing here broadcasts anything. ``x402`` decides when a transaction is
acceptable, and only then does the facilitator sign the fee-payer slot.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..encoding import b58encode
from ..keys import verify as verify_signature

SYSTEM_PROGRAM = "11111111111111111111111111111111"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ASSOCIATED_TOKEN_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
TRANSFER_CHECKED = 12


class SvmError(ValueError):
    pass


def shortvec(value: int) -> bytes:
    if value < 0:
        raise SvmError("shortvec cannot be negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def read_shortvec(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise SvmError("truncated shortvec")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 28:
            raise SvmError("shortvec too large")


@dataclass
class Instruction:
    program_id: str
    accounts: list[str]
    data: bytes

    @property
    def kind(self) -> str:
        if self.program_id == SYSTEM_PROGRAM and len(self.data) >= 4:
            return f"system:{int.from_bytes(self.data[:4], 'little')}"
        if self.program_id in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM) and self.data:
            return f"token:{self.data[0]}"
        return "unknown"


@dataclass
class Transaction:
    version: str
    signatures: list[bytes]
    required_signatures: int
    keys: list[str]
    blockhash: str
    instructions: list[Instruction]
    message: bytes
    raw: bytes
    has_lookups: bool = False

    @property
    def fee_payer(self) -> str:
        return self.keys[0] if self.keys else ""


def decode(raw: bytes) -> Transaction:
    if not raw:
        raise SvmError("empty transaction")
    offset = 0
    version = "legacy"
    # The signature count precedes the message; the version prefix belongs to
    # the message, not to the transaction prologue.
    count, offset = read_shortvec(raw, offset)
    if count < 1 or count > 32:
        raise SvmError("implausible signature count")
    signatures = []
    for _ in range(count):
        if offset + 64 > len(raw):
            raise SvmError("truncated signature")
        signatures.append(raw[offset:offset + 64])
        offset += 64
    message_start = offset
    if offset >= len(raw):
        raise SvmError("empty message")
    if raw[offset] & 0x80:
        version = f"v{raw[offset] & 0x7F}"
        if version != "v0":
            raise SvmError(f"unsupported transaction version {version}")
        offset += 1
    if offset + 3 > len(raw):
        raise SvmError("truncated message header")
    required, _readonly_signed, _readonly_unsigned = raw[offset:offset + 3]
    offset += 3
    key_count, offset = read_shortvec(raw, offset)
    keys = []
    for _ in range(key_count):
        if offset + 32 > len(raw):
            raise SvmError("truncated account key")
        keys.append(b58encode(raw[offset:offset + 32]))
        offset += 32
    if offset + 32 > len(raw):
        raise SvmError("truncated blockhash")
    blockhash = b58encode(raw[offset:offset + 32])
    offset += 32
    instruction_count, offset = read_shortvec(raw, offset)
    instructions = []
    for _ in range(instruction_count):
        if offset >= len(raw):
            raise SvmError("truncated instruction")
        program_index = raw[offset]
        offset += 1
        account_count, offset = read_shortvec(raw, offset)
        indices = list(raw[offset:offset + account_count])
        offset += account_count
        data_len, offset = read_shortvec(raw, offset)
        payload = raw[offset:offset + data_len]
        offset += data_len
        if program_index >= len(keys) or any(index >= len(keys) for index in indices):
            raise SvmError("instruction references an unknown account")
        instructions.append(Instruction(
            program_id=keys[program_index],
            accounts=[keys[index] for index in indices],
            data=payload,
        ))
    has_lookups = False
    if version == "v0":
        if offset >= len(raw):
            raise SvmError("truncated lookup table count")
        lookup_count, offset = read_shortvec(raw, offset)
        if lookup_count:
            has_lookups = True
            # Consume the section so the message hash stays exact.
            for _ in range(lookup_count):
                if offset + 32 > len(raw):
                    raise SvmError("truncated lookup table")
                offset += 32
                writable, offset = read_shortvec(raw, offset)
                offset += writable
                readonly, offset = read_shortvec(raw, offset)
                offset += readonly
    if offset != len(raw):
        raise SvmError(f"trailing bytes in transaction ({len(raw) - offset})")
    return Transaction(
        version=version, signatures=signatures, required_signatures=required,
        keys=keys, blockhash=blockhash, instructions=instructions,
        message=raw[message_start:], raw=raw, has_lookups=has_lookups,
    )


def decode_transfer_checked(data: bytes) -> dict:
    if len(data) < 10 or data[0] != TRANSFER_CHECKED:
        raise SvmError("not a TransferChecked instruction")
    amount = int.from_bytes(data[1:9], "little")
    decimals = data[9]
    return {"amount": amount, "decimals": decimals}


def signed_by(transaction: Transaction) -> dict:
    """Which signer slots carry a valid signature for this exact message."""
    results = {}
    for index in range(min(transaction.required_signatures, len(transaction.keys))):
        signature = transaction.signatures[index] if index < len(transaction.signatures) else b""
        key = transaction.keys[index]
        if not signature or not any(signature):
            results[key] = "empty"
            continue
        import base64
        from ..encoding import b64encode
        results[key] = "valid" if verify_signature(
            b64encode(bytes(_b58(key))), b64encode(bytes(signature)), transaction.message
        ) else "invalid"
    return results


def _b58(text: str) -> bytes:
    from ..encoding import b58decode
    return b58decode(text)


def sign_slot(transaction: Transaction, slot: int, signer) -> bytes:
    """Return the raw transaction with one signature slot filled in."""
    if slot < 0 or slot >= len(transaction.signatures):
        raise SvmError(f"no signature slot {slot}")
    signature = signer.sign(transaction.message)
    body = transaction.raw
    count, offset = read_shortvec(body, 0)
    if slot >= count:
        raise SvmError(f"slot {slot} is outside the signature block")
    updated = bytearray(body)
    updated[offset + 64 * slot:offset + 64 * (slot + 1)] = signature
    return bytes(updated)


def fill_fee_payer(transaction: Transaction, signer) -> bytes:
    """Sign slot 0, refusing to sign someone else's transaction as fee payer."""
    if transaction.fee_payer != signer.address:
        raise SvmError("facilitator is not the fee payer of this transaction")
    return sign_slot(transaction, 0, signer)


def is_native_transfer(instruction: Instruction) -> bool:
    return (instruction.program_id == SYSTEM_PROGRAM and len(instruction.data) >= 12
            and int.from_bytes(instruction.data[:4], "little") == 2)


def native_amount(instruction: Instruction) -> int:
    if not is_native_transfer(instruction):
        raise SvmError("not a system transfer")
    return int.from_bytes(instruction.data[4:12], "little")


def transfer_checked(instruction: Instruction) -> dict:
    if instruction.program_id not in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
        raise SvmError("not an SPL token instruction")
    decoded = decode_transfer_checked(instruction.data)
    if len(instruction.accounts) < 4:
        raise SvmError("TransferChecked needs four accounts")
    source, mint, destination, owner = instruction.accounts[:4]
    return {"source": source, "mint": mint, "destination": destination,
            "owner": owner, **decoded}


# --------------------------------------------------------------- client build

def build_transfer_checked(*, fee_payer: str, payer: str, source: str,
                           mint: str, destination: str, amount: int,
                           decimals: int, blockhash: str,
                           program_id: str = TOKEN_PROGRAM,
                           recent_priority_fee: int = 0) -> bytes:
    """Build an unsigned v0 transaction paying ``amount`` of ``mint``.

    ``signatures`` are zeroed. The payer signs it; the fee payer co-signs later.
    The account order keeps the fee payer first, as Solana requires.
    """
    from ..encoding import b58decode
    keys = [fee_payer, payer, source, destination, mint, program_id]
    if recent_priority_fee:
        keys.append("ComputeBudget111111111111111111111111111111")
    index = {key: position for position, key in enumerate(keys)}
    instructions = []
    if recent_priority_fee:
        import struct
        instructions.append((index["ComputeBudget111111111111111111111111111111"], [],
                             b"\x03" + struct.pack("<Q", recent_priority_fee)))
    data = bytes([TRANSFER_CHECKED]) + int(amount).to_bytes(8, "little") + bytes([decimals])
    instructions.append((
        index[program_id],
        [index[source], index[mint], index[destination], index[payer]],
        data,
    ))
    # fee payer and payer sign; mint and program are read-only.
    signer_count = 2
    writable_unsigned = 2  # source and destination token accounts
    readonly_unsigned = len(keys) - signer_count - writable_unsigned
    message = bytearray([0x80, signer_count, 0, readonly_unsigned])
    message += shortvec(len(keys)) + b"".join(b58decode(key) for key in keys)
    message += b58decode(blockhash)
    message += shortvec(len(instructions))
    for program_index, accounts, payload in instructions:
        message += bytes([program_index]) + shortvec(len(accounts)) + bytes(accounts)
        message += shortvec(len(payload)) + payload
    message += shortvec(0)  # no address table lookups
    signatures = b"\x00" * 64 * 2
    return shortvec(2) + signatures + bytes(message)


def message_hash(raw: bytes) -> str:
    transaction = decode(raw)
    return hashlib.sha256(transaction.message).hexdigest()
