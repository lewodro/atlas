"""Bitcoin model-commitment adapter.

A commitment is an ``OP_RETURN`` output carrying the canonical Atlas memo:
the release id, the model and manifest commitments, the publisher's Ed25519
public key, the manifest signature and a signature over the memo itself.

That is an ordinary Bitcoin transaction with a data output, not an Ordinals
inscription. An Ordinals envelope would put the data in a taproot script-path
spend, which permits much larger payloads and creates a satoshi-bound
inscription. This adapter deliberately does the simpler thing and says so.
The practical consequence is size: the default relay policy
(``-datacarriersize=83``) rejects the memo, so a node must be configured with
a larger limit. On regtest that is an operator flag; on public networks a
taproot envelope would be the correct route.

Writes use a bitcoind wallet over JSON-RPC. No private key ever passes
through Atlas, and no mainnet write is possible unless ``ATLAS_ALLOW_MAINNET=1``
is set by the operator.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ..canonical import canonical_bytes, canonical_text
from ..keys import Keypair, verify
from ..manifest import commitment, model_commitment, signing_payload
from ..net import open_url
from .base import ChainError, NetworkRefused, Publication

COMMITMENT_PROTOCOL = "atlas-model/1"
OP_RETURN = 0x6A

NETWORKS = {
    "mainnet": "http://127.0.0.1:8332",
    "testnet": "http://127.0.0.1:18332",
    "signet": "http://127.0.0.1:38332",
    "regtest": "http://127.0.0.1:18443",
}

MAX_STANDARD_DATA = 83


class BitcoinError(ChainError):
    pass


def _push(data: bytes) -> bytes:
    """Minimal script push encoding for a data element."""
    length = len(data)
    if length < 0x4C:
        return bytes([length]) + data
    if length <= 0xFF:
        return b"\x4c" + bytes([length]) + data
    if length <= 0xFFFF:
        return b"\x4d" + length.to_bytes(2, "little") + data
    return b"\x4e" + length.to_bytes(4, "little") + data


def op_return_script(data: bytes) -> bytes:
    if not data:
        raise BitcoinError("an OP_RETURN output needs data")
    if len(data) > 520:
        raise BitcoinError(
            f"OP_RETURN data is {len(data)} bytes; Bitcoin limits one script "
            "element to 520. Use a taproot envelope for larger payloads."
        )
    return bytes([OP_RETURN]) + _push(data)


def read_op_return(script_hex: str) -> bytes | None:
    """Decode the data payload of a nulldata script, or None if it is not one."""
    try:
        script = bytes.fromhex(script_hex)
    except ValueError:
        return None
    if len(script) < 2 or script[0] != OP_RETURN:
        return None
    opcode = script[1]
    offset = 2
    if opcode < 0x4C:
        length = opcode
    elif opcode == 0x4C:
        length = script[offset]
        offset += 1
    elif opcode == 0x4D:
        length = int.from_bytes(script[offset:offset + 2], "little")
        offset += 2
    elif opcode == 0x4E:
        length = int.from_bytes(script[offset:offset + 4], "little")
        offset += 4
    else:
        return None
    data = script[offset:offset + length]
    if len(data) != length:
        return None
    return data


class BitcoinRpc:
    def __init__(self, url: str, *, user: str | None = None,
                 password: str | None = None, cookie: str | None = None,
                 wallet: str | None = None, timeout: float = 60.0):
        self.base_url = url.rstrip("/")
        self.wallet = wallet
        self.url = self.base_url + (f"/wallet/{wallet}" if wallet else "")
        self.timeout = timeout
        self.headers = {"Content-Type": "application/json"}
        if cookie and Path(cookie).is_file():
            token = Path(cookie).read_text(encoding="utf-8").strip()
            self.headers["Authorization"] = "Basic " + base64.b64encode(
                token.encode("utf-8")).decode("ascii")
        elif user is not None:
            self.headers["Authorization"] = "Basic " + base64.b64encode(
                f"{user}:{password or ''}".encode("utf-8")).decode("ascii")

    def with_wallet(self, wallet: str) -> "BitcoinRpc":
        clone = BitcoinRpc(self.base_url, wallet=wallet)
        clone.headers = dict(self.headers)
        return clone

    def call(self, method: str, params: list | None = None):
        import urllib.request
        payload = json.dumps({"jsonrpc": "2.0", "id": "atlas",
                              "method": method, "params": params or []}).encode()
        request = urllib.request.Request(self.url, data=payload, headers=self.headers)
        try:
            with open_url(request, timeout=self.timeout) as response:
                body = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:400]
            try:
                parsed = json.loads(detail)
                detail = parsed.get("error", {}).get("message", detail)
            except json.JSONDecodeError:
                pass
            raise BitcoinError(f"{method}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise BitcoinError(f"{method}: cannot reach bitcoind at {self.url}: "
                               f"{exc.reason}") from exc
        if body.get("error"):
            error = body["error"]
            raise BitcoinError(f"{method}: {error.get('message', error)}")
        return body.get("result")


def rpc_for(network: str = "regtest", url: str | None = None,
            wallet: str | None = None) -> BitcoinRpc:
    network = (network or "regtest").lower()
    if network not in NETWORKS:
        raise BitcoinError(f"unknown Bitcoin network: {network}")
    url = url or os.getenv("ATLAS_BITCOIN_RPC") or NETWORKS[network]
    cookie = os.getenv("ATLAS_BITCOIN_COOKIE") or None
    return BitcoinRpc(
        url, user=os.getenv("ATLAS_BITCOIN_RPC_USER"),
        password=os.getenv("ATLAS_BITCOIN_RPC_PASSWORD"), cookie=cookie,
        wallet=wallet,
    )


def commitment_payload(document: dict, keypair: Keypair) -> dict:
    """The same short-field memo the Solana adapter writes, self-signed."""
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


def verify_payload(payload: dict) -> bool:
    if not isinstance(payload, dict) or payload.get("p") != COMMITMENT_PROTOCOL:
        return False
    if payload.get("op") != "commitment":
        return False
    body = {key: value for key, value in payload.items() if key != "sig"}
    return verify(payload.get("pub", ""), payload.get("sig", ""),
                  canonical_bytes(body))


class BitcoinAdapter:
    chain = "bitcoin"

    def __init__(self, rpc: BitcoinRpc | None = None):
        self._rpc = rpc

    def _guard(self, network: str, rpc: BitcoinRpc) -> str:
        info = rpc.call("getblockchaininfo", []) or {}
        observed = info.get("chain")
        expected = {"mainnet": "main", "testnet": "test", "signet": "signet",
                    "regtest": "regtest"}.get(network)
        if expected and observed != expected:
            raise BitcoinError(f"node is on {observed!r}, expected {expected!r}")
        if observed == "main" and os.getenv("ATLAS_ALLOW_MAINNET") != "1":
            raise NetworkRefused(
                "refusing Bitcoin mainnet; set ATLAS_ALLOW_MAINNET=1 only for an "
                "approved, funded operation"
            )
        return observed

    def _wallet(self, rpc: BitcoinRpc, wallet: str | None) -> BitcoinRpc:
        name = wallet or rpc.wallet or "atlas"
        loaded = rpc.call("listwallets", []) or []
        if name not in loaded:
            try:
                rpc.call("createwallet", [name])
            except BitcoinError:
                rpc.call("loadwallet", [name])
        return rpc.with_wallet(name)

    def publish(self, document: dict, keypair: Keypair, *, network: str = "regtest",
                rpc_url: str | None = None, allow_mainnet: bool = False,
                confirm: bool = True, wallet: str | None = None,
                mine: bool = True, **_) -> Publication:
        if not document.get("signature"):
            raise BitcoinError("refusing to publish an unsigned manifest")
        rpc = self._rpc or rpc_for(network, rpc_url)
        self._guard(network, rpc)
        wallet_rpc = self._wallet(rpc, wallet)
        payload = commitment_payload(document, keypair)
        data = canonical_text(payload).encode("utf-8")
        # Bitcoin Core wraps the "data" output field in OP_RETURN itself.
        raw = wallet_rpc.call(
            "createrawtransaction", [[], [{"data": data.hex()}]]
        )
        address = wallet_rpc.call("getnewaddress", ["atlas-commitment", "bech32"])
        funded = wallet_rpc.call("fundrawtransaction", [raw, {"changePosition": 1}])
        signed = wallet_rpc.call("signrawtransactionwithwallet", [funded["hex"]])
        if not signed.get("complete"):
            raise BitcoinError("wallet could not sign the commitment transaction")
        txid = wallet_rpc.call("sendrawtransaction", [signed["hex"]])
        if confirm and mine:
            wallet_rpc.call("generatetoaddress", [1, address])
        raw_tx = wallet_rpc.call("getrawtransaction", [txid, True])
        confirmations = int(raw_tx.get("confirmations") or 0)
        return Publication(
            chain="bitcoin", network=network,
            release_id=document["release_id"],
            model_commitment=model_commitment(document),
            manifest_hash=commitment(document),
            artifact_root=document["artifact_root"],
            publisher=keypair.address, tx=txid, status="confirmed" if confirmations else "submitted",
            slot=None, explorer=None,
            created_at=datetime.now(timezone.utc).replace(microsecond=0)
                               .isoformat().replace("+00:00", "Z"),
            memo=payload,
            extra={"confirmations": confirmations, "data_bytes": len(data),
                   "standard": len(data) + 2 <= MAX_STANDARD_DATA},
        )

    def verify_publication(self, tx: str, *, network: str = "regtest",
                           rpc_url: str | None = None,
                           allow_mainnet: bool = False,
                           document: dict | None = None, **_) -> dict:
        rpc = self._rpc or rpc_for(network, rpc_url)
        observed = self._guard(network, rpc)
        try:
            raw_tx = rpc.call("getrawtransaction", [tx, True])
        except BitcoinError as exc:
            return {"ok": False, "reason": f"transaction not found: {exc}"}
        payload = None
        for output in raw_tx.get("vout") or []:
            script = output.get("scriptPubKey") or {}
            if script.get("type") != "nulldata" and not (script.get("hex") or "").startswith("6a"):
                continue
            data = read_op_return(script.get("hex", ""))
            if not data:
                continue
            try:
                candidate = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if candidate.get("p") == COMMITMENT_PROTOCOL:
                payload = candidate
                break
        if payload is None:
            return {"ok": False, "reason": "no Atlas commitment payload in this transaction"}
        if not verify_payload(payload):
            return {"ok": False, "reason": "commitment signature is invalid"}
        if document is not None:
            expected = {"rel": document["release_id"],
                        "mc": model_commitment(document),
                        "mh": commitment(document)}
            mismatched = [key for key, value in expected.items()
                          if payload.get(key) != value]
            if mismatched:
                return {"ok": False, "reason": "payload does not match manifest: "
                                               + ", ".join(mismatched)}
            if not verify(payload["pub"], payload.get("msig", ""),
                          signing_payload(document)):
                return {"ok": False,
                        "reason": "payload does not carry a valid manifest signature"}
        confirmations = int(raw_tx.get("confirmations") or 0)
        return {
            "ok": True,
            "chain": "bitcoin",
            "network": network,
            "node_chain": observed,
            "tx": tx,
            "confirmations": confirmations,
            "blockhash": raw_tx.get("blockhash"),
            "publisher": payload.get("pub"),
            "release_id": payload.get("rel"),
            "model_commitment": payload.get("mc"),
            "manifest_hash": payload.get("mh"),
            "verified_against_manifest": document is not None,
        }
