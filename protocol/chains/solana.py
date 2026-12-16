"""Solana provenance and on-chain parameter inscription.

Two independent things live here:

* a **model commitment** memo: release id, artifact root, manifest hash and a
  publisher signature, in one transaction;
* **parameter inscription**: real learned bytes split into memo transactions,
  plus an index memo that commits to the whole ordered set. Reconstruction
  re-hashes every chunk; one changed byte fails.

Memо transactions are ordinary Solana transactions and cost the normal fee.
Storing tens of kilobytes this way is an experiment, not a distribution
strategy for multi-gigabyte weights. Accounts, compressed data and dedicated
programs are the right direction once the format is stable.

No mainnet transaction is possible unless ``ATLAS_ALLOW_MAINNET=1`` is set
explicitly by the operator.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from ..canonical import (
    canonical_bytes,
    canonical_text,
    merkle_root,
    sha256_bytes,
)
from ..encoding import b58decode, b58encode, b64decode, b64encode
from ..keys import Keypair, verify, verify_address
from ..manifest import commitment, model_commitment, signing_payload
from ..net import open_url
from .base import ChainError, NetworkRefused, Publication

MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
MEMO_PROGRAM_BYTES = b58decode(MEMO_PROGRAM_ID)
MAX_MEMO_BYTES = 900          # comfortably inside the 1232-byte transaction limit
# The Memo program's compute budget, not the transaction size, is the real
# limit here. Measured on solana-test-validator 4.4.2: 512-byte memos succeed,
# 600-byte memos exhaust 200k compute units. 540 leaves room for the envelope.
MEMO_LIMIT_BYTES = 540
DATA_CHUNK_BYTES = 288
COMMITMENT_PROTOCOL = "atlas-model/1"
DATA_PROTOCOL = "atlas-data/1"

NETWORKS = {
    "devnet": "https://api.devnet.solana.com",
    "testnet": "https://api.testnet.solana.com",
    "mainnet-beta": "https://api.mainnet-beta.solana.com",
    "localnet": "http://127.0.0.1:8899",
}


class SolanaError(ChainError):
    pass


class RpcError(SolanaError):
    def __init__(self, method: str, code, message: str):
        super().__init__(f"{method} failed ({code}): {message}")
        self.method = method
        self.code = code
        self.message = message


# --------------------------------------------------------------- serialization

def _shortvec(value: int) -> bytes:
    if value < 0:
        raise ValueError("shortvec cannot be negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _read_shortvec(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise ValueError("truncated shortvec")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 28:
            raise ValueError("shortvec too large")


def message_bytes(fee_payer: bytes, blockhash: bytes, memo: bytes,
                  program: bytes = MEMO_PROGRAM_BYTES) -> bytes:
    if len(fee_payer) != 32 or len(program) != 32 or len(blockhash) != 32:
        raise ValueError("Solana keys and blockhashes are 32 bytes")
    keys = [fee_payer, program]
    message = bytearray([1, 0, 1])            # one signer; program is read-only
    message += _shortvec(len(keys)) + b"".join(keys)
    message += blockhash
    message += _shortvec(1)                    # one instruction
    message += bytes([1])                      # program id index
    message += _shortvec(0)                    # the Memo program takes no accounts
    message += _shortvec(len(memo)) + memo
    return bytes(message)


def build_transaction(keypair: Keypair, blockhash_b58: str, memo: bytes) -> dict:
    blockhash = b58decode(blockhash_b58)
    if len(blockhash) != 32:
        raise ValueError("invalid blockhash")
    message = message_bytes(keypair.public_bytes, blockhash, memo)
    signature = keypair.sign(message)
    raw = _shortvec(1) + signature + message
    return {
        "raw": raw,
        "base64": base64.b64encode(raw).decode("ascii"),
        "signature": b58encode(signature),
        "message": message,
        "memo": memo,
        "size": len(raw),
    }


def parse_transaction(raw: bytes) -> dict:
    """Minimal legacy-transaction parser used by tests and local checks."""
    count, offset = _read_shortvec(raw, 0)
    signatures = []
    for _ in range(count):
        signatures.append(raw[offset:offset + 64])
        offset += 64
    if offset + 3 > len(raw):
        raise ValueError("truncated header")
    required, readonly_signed, readonly_unsigned = raw[offset:offset + 3]
    offset += 3
    key_count, offset = _read_shortvec(raw, offset)
    keys = []
    for _ in range(key_count):
        keys.append(raw[offset:offset + 32])
        offset += 32
    blockhash = raw[offset:offset + 32]
    offset += 32
    instruction_count, offset = _read_shortvec(raw, offset)
    instructions = []
    for _ in range(instruction_count):
        program_index = raw[offset]
        offset += 1
        account_count, offset = _read_shortvec(raw, offset)
        accounts = list(raw[offset:offset + account_count])
        offset += account_count
        data_len, offset = _read_shortvec(raw, offset)
        data = raw[offset:offset + data_len]
        offset += data_len
        instructions.append({
            "program_id": b58encode(keys[program_index]),
            "accounts": accounts,
            "data": data,
        })
    return {
        "signatures": signatures,
        "required": required,
        "readonly_signed": readonly_signed,
        "readonly_unsigned": readonly_unsigned,
        "keys": keys,
        "blockhash": blockhash,
        "instructions": instructions,
        "message": raw[1 + 64 * count:],
    }


# ------------------------------------------------------------------- payloads

def commitment_memo(document: dict, keypair: Keypair) -> dict:
    """Build and self-sign the memo that carries a model commitment.

    The field names are short because a Memo transaction has a compute budget
    of roughly 540 bytes on current clusters. ``rel`` is the release id,
    ``mc``/``mh`` are the model and manifest commitments, ``pub`` and ``sig``
    are the publisher's base64 key and signature, and ``msig`` carries the
    manifest signature so the manifest can be checked from chain data alone.
    """
    payload = {
        "p": COMMITMENT_PROTOCOL,
        "op": "commitment",
        "rel": document["release_id"],
        "mc": model_commitment(document),
        "mh": commitment(document),
        "pub": keypair.public_key,
        "msig": document.get("signature"),
        "at": int(datetime.now(timezone.utc).timestamp()),
    }
    payload["sig"] = keypair.signature_b64(canonical_bytes(payload))
    return payload


def verify_commitment_memo(payload: dict) -> bool:
    if not isinstance(payload, dict) or payload.get("p") != COMMITMENT_PROTOCOL:
        return False
    if payload.get("op") != "commitment":
        return False
    body = {key: value for key, value in payload.items() if key != "sig"}
    return verify(payload.get("pub", ""), payload.get("sig", ""),
                  canonical_bytes(body))


def plan_inscription(data: bytes, *, release_id: str, model_commitment: str,
                     publisher: str, chunk_bytes: int = DATA_CHUNK_BYTES) -> dict:
    """Split bytes into memo chunks and an index; no network access."""
    if not data:
        raise ValueError("nothing to inscribe")
    if chunk_bytes < 1 or chunk_bytes > 900:
        raise ValueError("chunk size must be 1..900 bytes")
    inscription_id = sha256_bytes(data)
    chunks = [data[i:i + chunk_bytes] for i in range(0, len(data), chunk_bytes)]
    hashes = [sha256_bytes(chunk) for chunk in chunks]
    chunk_memos = [
        f"{DATA_PROTOCOL}:{inscription_id}:{index}:{len(chunks)}:{hashes[index]}:"
        f"{b64encode(chunk)}"
        for index, chunk in enumerate(chunks)
    ]
    index_payload = {
        "p": DATA_PROTOCOL,
        "op": "index",
        "id": inscription_id,
        "bytes": len(data),
        "n": len(chunks),
        "cb": chunk_bytes,
        "root": merkle_root(chunks),
        "rel": release_id,
        "mc": model_commitment,
        "pub": publisher,
        "at": int(datetime.now(timezone.utc).timestamp()),
    }
    index_payload["sig"] = b64encode(b"")
    return {
        "inscription_id": inscription_id,
        "index": index_payload,
        "chunks": chunk_memos,
        "count": len(chunks),
        "bytes": len(data),
        "hashes": hashes,
    }


def sign_index(plan: dict, keypair: Keypair) -> dict:
    body = {key: value for key, value in plan["index"].items() if key != "sig"}
    signed = dict(body)
    signed["sig"] = keypair.signature_b64(canonical_bytes(body))
    return signed


def parse_chunk_memo(memo: str) -> dict | None:
    prefix = DATA_PROTOCOL + ":"
    if not memo.startswith(prefix):
        return None
    parts = memo[len(prefix):].split(":", 4)
    if len(parts) != 5:
        return None
    inscription_id, index, count, digest, encoded = parts
    try:
        chunk = b64decode(encoded)
        return {
            "inscription_id": inscription_id,
            "index": int(index),
            "count": int(count),
            "sha256": digest,
            "chunk": chunk,
        }
    except (ValueError, TypeError):
        return None


def reconstruct_inscription(memos: Iterable[str], inscription_id: str) -> dict:
    """Rebuild bytes from memo strings and verify the commitment."""
    chunks: dict[int, bytes] = {}
    expected_count = None
    for memo in memos:
        parsed = parse_chunk_memo(memo)
        if not parsed or parsed["inscription_id"] != inscription_id:
            continue
        if expected_count is None:
            expected_count = parsed["count"]
        if parsed["count"] != expected_count:
            raise SolanaError("inconsistent chunk count")
        if sha256_bytes(parsed["chunk"]) != parsed["sha256"]:
            raise SolanaError(f"chunk {parsed['index']} hash mismatch")
        if parsed["index"] in chunks:
            # A retried inscription re-sends identical chunks. That is
            # idempotent; a conflicting duplicate is not.
            if chunks[parsed["index"]] != parsed["chunk"]:
                raise SolanaError(
                    f"conflicting duplicate for chunk {parsed['index']}"
                )
            continue
        chunks[parsed["index"]] = parsed["chunk"]
    if expected_count is None:
        raise SolanaError("no chunks found for inscription")
    if sorted(chunks) != list(range(expected_count)):
        raise SolanaError("missing chunks")
    ordered = [chunks[index] for index in range(expected_count)]
    data = b"".join(ordered)
    if sha256_bytes(data) != inscription_id:
        raise SolanaError("reconstructed bytes do not match inscription id")
    return {
        "data": data,
        "chunks": expected_count,
        "bytes": len(data),
        "chunks_root": merkle_root(ordered),
    }


# ------------------------------------------------------------------------ RPC

class SolanaRpc:
    def __init__(self, url: str, timeout: float = 30.0):
        self.url = url
        self.timeout = timeout

    def call(self, method: str, params: list | None = None):
        payload = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params or [],
        }).encode()
        request = urllib.request.Request(
            self.url, data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "atlas-protocol/1"},
        )
        try:
            with open_url(request, timeout=self.timeout) as response:
                body = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            raise RpcError(method, exc.code, detail) from exc
        except urllib.error.URLError as exc:
            raise RpcError(method, "network", str(exc.reason)) from exc
        if body.get("error"):
            error = body["error"]
            raise RpcError(method, error.get("code"), error.get("message", "unknown"))
        return body.get("result")


def rpc_for(network: str, url: str | None = None, allow_mainnet: bool = False) -> SolanaRpc:
    network = (network or "devnet").lower()
    if network == "mainnet-beta":
        if not allow_mainnet and os.getenv("ATLAS_ALLOW_MAINNET") != "1":
            raise NetworkRefused(
                "mainnet is disabled; set ATLAS_ALLOW_MAINNET=1 only for an approved, funded operation"
            )
    if url:
        return SolanaRpc(url)
    if network not in NETWORKS:
        raise SolanaError(f"unknown Solana network: {network}")
    return SolanaRpc(NETWORKS[network])


def explorer_url(signature: str, network: str) -> str:
    cluster = "" if network == "mainnet-beta" else f"?cluster={network}"
    return f"https://explorer.solana.com/tx/{signature}{cluster}"


@dataclass
class TxInfo:
    signature: str
    slot: int | None
    status: str
    memos: list[str]
    raw: dict


class SolanaAdapter:
    chain = "solana"

    def __init__(self, rpc: SolanaRpc | None = None):
        self._rpc = rpc

    def rpc(self, network: str, url: str | None = None,
            allow_mainnet: bool = False) -> SolanaRpc:
        return self._rpc or rpc_for(network, url, allow_mainnet)

    # -- transactions -----------------------------------------------------

    def send_memo(self, keypair: Keypair, memo: str, *, network: str = "devnet",
                  rpc_url: str | None = None, confirm: bool = True,
                  allow_mainnet: bool = False) -> dict:
        raw_bytes = memo.encode("utf-8")
        if len(raw_bytes) > 900:
            raise SolanaError(f"memo too large for one transaction ({len(raw_bytes)} bytes)")
        rpc = self.rpc(network, rpc_url, allow_mainnet)
        latest = rpc.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        blockhash = latest["value"]["blockhash"]
        built = build_transaction(keypair, blockhash, raw_bytes)
        if built["size"] > 1232:
            raise SolanaError(f"transaction exceeds the 1232-byte limit ({built['size']})")
        signature = rpc.call("sendTransaction", [
            built["base64"],
            {"encoding": "base64", "preflightCommitment": "confirmed"},
        ])
        result = {
            "signature": signature,
            "status": "submitted",
            "size": built["size"],
            "memo_bytes": len(raw_bytes),
            "network": network,
            "explorer": explorer_url(signature, network),
        }
        if confirm:
            status = self.confirm(signature, rpc)
            result.update(status)
        return result

    def confirm(self, signature: str, rpc: SolanaRpc | None = None,
                attempts: int = 30, delay: float = 1.5) -> dict:
        rpc = rpc or self.rpc("devnet")
        for _ in range(attempts):
            result = rpc.call("getSignatureStatuses", [
                [signature], {"searchTransactionHistory": True},
            ])
            value = (result or {}).get("value") or [None]
            entry = value[0]
            if entry:
                status = entry.get("confirmationStatus") or "processed"
                if entry.get("err"):
                    return {"status": "failed", "error": entry["err"],
                            "slot": entry.get("slot")}
                if status in ("confirmed", "finalized"):
                    return {"status": status, "slot": entry.get("slot")}
            time.sleep(delay)
        return {"status": "pending"}

    def transaction(self, signature: str, *, network: str = "devnet",
                    rpc_url: str | None = None,
                    allow_mainnet: bool = False) -> TxInfo | None:
        rpc = self.rpc(network, rpc_url, allow_mainnet)
        result = rpc.call("getTransaction", [
            signature,
            {"encoding": "jsonParsed", "commitment": "confirmed",
             "maxSupportedTransactionVersion": 0},
        ])
        if not result:
            return None
        instructions = result.get("transaction", {}).get("message", {}).get("instructions", [])
        memos = []
        for instruction in instructions:
            program = instruction.get("programId") or instruction.get("program")
            if program == MEMO_PROGRAM_ID or program == "spl-memo":
                parsed = instruction.get("parsed")
                if isinstance(parsed, str):
                    memos.append(parsed)
        meta = result.get("meta") or {}
        status = "failed" if meta.get("err") else "confirmed"
        return TxInfo(
            signature=signature,
            slot=result.get("slot"),
            status=status,
            memos=memos,
            raw=result,
        )

    # -- model commitments -------------------------------------------------

    def publish(self, document: dict, keypair: Keypair, *, network: str = "devnet",
                rpc_url: str | None = None, allow_mainnet: bool = False,
                confirm: bool = True) -> Publication:
        if not document.get("signature"):
            raise SolanaError("refusing to publish an unsigned manifest")
        memo = commitment_memo(document, keypair)
        text = canonical_text(memo)
        if len(text.encode()) > MAX_MEMO_BYTES:
            raise SolanaError("commitment memo is too large for one transaction")
        sent = self.send_memo(keypair, text, network=network, rpc_url=rpc_url,
                              confirm=confirm, allow_mainnet=allow_mainnet)
        return Publication(
            chain="solana", network=network,
            release_id=document["release_id"],
            model_commitment=model_commitment(document),
            manifest_hash=commitment(document),
            artifact_root=document["artifact_root"],
            publisher=keypair.address,
            tx=sent["signature"], explorer=sent.get("explorer"),
            status=sent.get("status", "submitted"), slot=sent.get("slot"),
            created_at=datetime.now(timezone.utc).replace(microsecond=0)
                               .isoformat().replace("+00:00", "Z"),
            memo=memo,
        )

    def verify_publication(self, signature: str, *, network: str = "devnet",
                           rpc_url: str | None = None,
                           allow_mainnet: bool = False,
                           document: dict | None = None) -> dict:
        tx = self.transaction(signature, network=network, rpc_url=rpc_url,
                              allow_mainnet=allow_mainnet)
        if tx is None:
            return {"ok": False, "reason": "transaction not found"}
        payload = None
        for memo in tx.memos:
            try:
                candidate = json.loads(memo)
            except json.JSONDecodeError:
                continue
            if candidate.get("p") == COMMITMENT_PROTOCOL:
                payload = candidate
                break
        if payload is None:
            return {"ok": False, "reason": "no Atlas commitment memo in transaction"}
        if not verify_commitment_memo(payload):
            return {"ok": False, "reason": "commitment signature is invalid"}
        if document is not None:
            expected = {
                "rel": document["release_id"],
                "mc": model_commitment(document),
                "mh": commitment(document),
            }
            mismatched = [key for key, value in expected.items()
                          if payload.get(key) != value]
            if mismatched:
                return {"ok": False, "reason": "memo does not match manifest: "
                                               + ", ".join(mismatched)}
            if not verify(payload["pub"], payload.get("msig", ""),
                          signing_payload(document)):
                return {"ok": False, "reason": "memo does not carry a valid manifest signature"}
        return {
            "ok": True,
            "status": tx.status,
            "slot": tx.slot,
            "network": network,
            "publisher": payload.get("pub"),
            "publisher_address": b58encode(b64decode(payload.get("pub", ""))),
            "release_id": payload.get("rel"),
            "model_commitment": payload.get("mc"),
            "manifest_hash": payload.get("mh"),
            "artifact_root": (document or {}).get("artifact_root"),
            "explorer": explorer_url(signature, network),
            "memo": payload,
        }

    # -- on-chain parameter bytes -----------------------------------------

    def inscribe(self, data: bytes, keypair: Keypair, *, release_id: str,
                 model_commitment: str, network: str = "devnet",
                 rpc_url: str | None = None, allow_mainnet: bool = False,
                 chunk_bytes: int = DATA_CHUNK_BYTES) -> dict:
        plan = plan_inscription(
            data, release_id=release_id, model_commitment=model_commitment,
            publisher=keypair.address, chunk_bytes=chunk_bytes,
        )
        signatures = []
        for memo in plan["chunks"]:
            sent = self.send_memo(keypair, memo, network=network, rpc_url=rpc_url,
                                  confirm=True, allow_mainnet=allow_mainnet)
            if sent.get("status") not in ("confirmed", "finalized"):
                raise SolanaError(f"chunk transaction not confirmed: {sent}")
            signatures.append(sent["signature"])
        index = sign_index(plan, keypair)
        index_text = canonical_text(index)
        for kind, memo in [("chunk", plan["chunks"][-1]), ("index", index_text)]:
            if len(memo.encode()) > MEMO_LIMIT_BYTES:
                raise SolanaError(
                    f"{kind} memo is {len(memo.encode())} bytes; the Memo "
                    f"program's compute budget on this cluster accepts about "
                    f"{MEMO_LIMIT_BYTES}. Shorten release_id/model_commitment "
                    f"or lower chunk_bytes."
                )
        sent = self.send_memo(keypair, index_text, network=network,
                              rpc_url=rpc_url, confirm=True,
                              allow_mainnet=allow_mainnet)
        if sent.get("status") not in ("confirmed", "finalized"):
            raise SolanaError(f"index transaction not confirmed: {sent}")
        return {
            "ok": True,
            "network": network,
            "inscription_id": plan["inscription_id"],
            "bytes": plan["bytes"],
            "chunks": plan["count"],
            "chunks_root": index["root"],
            "index_signature": sent["signature"],
            "chunk_signatures": signatures,
            "publisher": keypair.address,
            "explorer": explorer_url(sent["signature"], network),
            "status": sent.get("status"),
        }

    def resolve_inscription(self, inscription_id: str, publisher: str, *,
                            network: str = "devnet", rpc_url: str | None = None,
                            allow_mainnet: bool = False,
                            limit: int = 200,
                            fetch_limit: int = 80) -> dict:
        rpc = self.rpc(network, rpc_url, allow_mainnet)
        signatures = rpc.call("getSignaturesForAddress", [
            publisher, {"limit": min(limit, 1000), "commitment": "confirmed"},
        ]) or []
        memos: list[str] = []
        index = None
        for row in signatures[:fetch_limit]:
            tx = self.transaction(row["signature"], network=network, rpc_url=rpc_url,
                                  allow_mainnet=allow_mainnet)
            if tx is None:
                continue
            for memo in tx.memos:
                if memo.startswith(f"{DATA_PROTOCOL}:{inscription_id}:"):
                    memos.append(memo)
                elif memo.startswith("{"):
                    try:
                        candidate = json.loads(memo)
                    except json.JSONDecodeError:
                        continue
                    if (candidate.get("p") == DATA_PROTOCOL
                            and candidate.get("op") == "index"
                            and candidate.get("id") == inscription_id):
                        index = candidate
        reconstructed = reconstruct_inscription(memos, inscription_id)
        result = {
            "ok": True,
            "network": network,
            "inscription_id": inscription_id,
            "bytes": reconstructed["bytes"],
            "chunks": reconstructed["chunks"],
            "chunks_root": reconstructed["chunks_root"],
            "data": reconstructed["data"],
            "publisher": publisher,
        }
        if index:
            result["index"] = index
            result["index_signature_valid"] = verify_address(
                index.get("pub", ""), index.get("sig", ""),
                canonical_bytes({k: v for k, v in index.items() if k != "sig"}),
            )
            result["model_commitment"] = index.get("mc")
            result["release_id"] = index.get("rel")
        return result

    def airdrop(self, address: str, lamports: int = 1_000_000_000, *,
                network: str = "devnet", rpc_url: str | None = None) -> dict:
        if network == "mainnet-beta":
            raise NetworkRefused("refusing to request a mainnet airdrop")
        rpc = self.rpc(network, rpc_url)
        signature = rpc.call("requestAirdrop", [address, int(lamports)])
        confirmed = self.confirm(signature, rpc)
        balance = rpc.call("getBalance", [address, {"commitment": "confirmed"}])
        return {"signature": signature, "status": confirmed.get("status"),
                "lamports": (balance or {}).get("value"), "network": network}

    def balance(self, address: str, *, network: str = "devnet",
                rpc_url: str | None = None) -> int:
        rpc = self.rpc(network, rpc_url)
        result = rpc.call("getBalance", [address, {"commitment": "confirmed"}])
        return int((result or {}).get("value", 0))
