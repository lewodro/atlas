"""Ethereum-compatible model registry adapter.

Writes are signed by an external signer. Atlas never stores an EVM private
key: the operator supplies ``ATLAS_EVM_PRIVATE_KEY`` to the process or uses a
``cast`` keystore account. Reads are plain JSON-RPC, so verification works
without Foundry installed.

The contract (``contracts/src/AtlasRegistry.sol``) stores commitments only:
model commitment, manifest hash, artifact root, previous release, signature
hash, publisher address and timestamp. No weights, prompts or personal data.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from ..canonical import sha256_text
from ..manifest import commitment, model_commitment
from ..net import open_url
from ..paths import registry_dir
from .base import ChainError, NetworkRefused, Publication

# keccak256("get(bytes32)"), keccak256("publish(bytes32,bytes32,bytes32,bytes32,bytes32,bytes32)")
# and the Published event topic. Generated with `cast sig` / `cast keccak`;
# verified by tests.test_protocol_ethereum when cast is present.
GET_SELECTOR = "8eaa6ac0"
PUBLISH_SELECTOR = "d984c663"
PUBLISHED_TOPIC = "dee6a46cbb1cff9a7209fb6295ea8411e434086583af5ac50985b86d510f9c3f"
KNOWN_SELECTOR = "1f414f7f"
ZERO32 = "0" * 64

PUBLISH_SIGNATURE = "publish(bytes32,bytes32,bytes32,bytes32,bytes32,bytes32)"
LOCAL_NETWORKS = {"anvil", "local", "localhost", "dev", "hardhat"}


class EthereumError(ChainError):
    pass


def cast_binary() -> str | None:
    found = shutil.which("cast")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / "cast"
    return str(candidate) if candidate.is_file() else None


def forge_binary() -> str | None:
    found = shutil.which("forge")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / "forge"
    return str(candidate) if candidate.is_file() else None


def release_key(release_id: str) -> str:
    """bytes32 key derived from the Atlas release id (no truncation)."""
    return sha256_text(release_id)


def signature_hash(document: dict) -> str:
    return sha256_text(document.get("signature") or "")


def rpc(url: str, method: str, params: list, timeout: float = 30.0):
    import urllib.request
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                          "params": params}).encode()
    request = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "atlas-protocol/1"},
    )
    with open_url(request, timeout=timeout) as response:
        body = json.loads(response.read())
    if body.get("error"):
        raise EthereumError(f"{method}: {body['error'].get('message')}")
    return body.get("result")


def chain_id(url: str) -> int:
    try:
        return int(rpc(url, "eth_chainId", []), 16)
    except Exception as exc:
        raise EthereumError(f"cannot reach EVM RPC at {url}: {exc}") from exc


def registry_path(network: str, chain_id_value: int | None = None) -> Path:
    suffix = f"{network}-{chain_id_value}" if chain_id_value else network
    return registry_dir() / f"evm-{suffix}.json"


def load_registry(network: str, explicit: str | None = None,
                  chain_id_value: int | None = None) -> dict:
    if explicit:
        return {"address": explicit, "network": network}
    for candidate in (
        registry_path(network, chain_id_value),
        registry_path(network),
    ):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    for candidate in sorted(registry_dir().glob(f"evm-{network}-*.json"), reverse=True):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise EthereumError(
        "no Atlas registry address for this network; deploy one with "
        "`atlas model deploy-evm --network local` or pass --registry 0x..."
    )


def _words(data: str) -> list[str]:
    text = data[2:] if data.startswith("0x") else data
    if len(text) % 64:
        raise EthereumError("ABI data is not a sequence of 32-byte words")
    return [text[i:i + 64] for i in range(0, len(text), 64)]


def decode_release(data: str) -> dict:
    words = _words(data)
    if len(words) < 7:
        raise EthereumError(f"expected 7 ABI words, got {len(words)}")
    return {
        "model_commitment": words[0],
        "manifest_hash": words[1],
        "artifact_root": words[2],
        "previous": words[3],
        "signature_hash": words[4],
        "publisher": "0x" + words[5][24:],
        "created_at": int(words[6], 16),
    }


def encode_call(selector: str, key: str) -> str:
    return "0x" + selector + key


def decode_published_log(log: dict) -> dict:
    topics = log.get("topics") or []
    if len(topics) != 4:
        raise EthereumError("unexpected Published log shape")
    words = _words(log.get("data", "0x"))
    if len(words) < 5:
        raise EthereumError("unexpected Published log data")
    return {
        "key": topics[1][2:],
        "model_commitment": topics[2][2:],
        "publisher": "0x" + topics[3][-40:],
        "manifest_hash": words[0],
        "artifact_root": words[1],
        "previous": words[2],
        "signature_hash": words[3],
        "created_at": int(words[4], 16),
        "tx": log.get("transactionHash"),
        "block": int(log.get("blockNumber", "0x0"), 16),
        "address": log.get("address"),
    }


class EthereumAdapter:
    chain = "ethereum"

    def __init__(self, registry: str | None = None, cast: str | None = None):
        self.registry = registry
        self.cast = cast or cast_binary()

    # -- helpers ----------------------------------------------------------

    def _guard(self, rpc_url: str, network: str, allow_mainnet: bool) -> int:
        cid = chain_id(rpc_url)
        if cid == 1 and not allow_mainnet and os.getenv("ATLAS_ALLOW_MAINNET") != "1":
            raise NetworkRefused(
                "refusing Ethereum mainnet (chain id 1); set ATLAS_ALLOW_MAINNET=1 "
                "for an explicitly approved operation"
            )
        return cid

    def _send(self, rpc_url: str, to: str, signature: str, args: list[str],
              private_key: str, timeout: float = 120.0) -> dict:
        if not self.cast:
            raise EthereumError("cast is required to sign EVM transactions")
        command = [
            self.cast, "send", to, signature, *args,
            "--rpc-url", rpc_url, "--private-key", private_key, "--json",
        ]
        env = {**os.environ, "FOUNDRY_DISABLE_NIGHTLY_WARNING": "1"}
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=timeout, env=env)
        if result.returncode:
            raise EthereumError(f"cast send failed: {result.stderr.strip()[:600]}")
        text = result.stdout.strip()
        start = text.find("{")
        if start < 0:
            raise EthereumError(f"unexpected cast output: {text[:300]}")
        try:
            payload = json.loads(text[start:])
        except json.JSONDecodeError as exc:
            raise EthereumError(f"cannot parse cast output: {text[:300]}") from exc
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        return payload

    # -- deployment -------------------------------------------------------

    def deploy(self, *, rpc_url: str = "http://127.0.0.1:8545",
               network: str = "local", private_key: str | None = None,
               allow_mainnet: bool = False) -> dict:
        key = private_key or os.getenv("ATLAS_EVM_PRIVATE_KEY")
        if not key:
            raise EthereumError("set ATLAS_EVM_PRIVATE_KEY to deploy the registry")
        cid = self._guard(rpc_url, network, allow_mainnet)
        forge = forge_binary()
        if not forge:
            raise EthereumError("forge is required to deploy the registry")
        contracts = Path(__file__).resolve().parents[2] / "contracts"
        command = [
            forge, "create", "src/AtlasRegistry.sol:AtlasRegistry",
            "--rpc-url", rpc_url, "--private-key", key, "--json", "--broadcast",
        ]
        result = subprocess.run(command, cwd=contracts, capture_output=True,
                                text=True, timeout=300)
        if result.returncode:
            raise EthereumError(f"forge create failed: {result.stderr.strip()[:600]}")
        text = result.stdout
        start = text.find("{")
        payload = json.loads(text[start:]) if start >= 0 else {}
        address = payload.get("deployedTo") or payload.get("contractAddress")
        if not address:
            raise EthereumError(f"deployment produced no address: {text[:400]}")
        record = {
            "network": network,
            "chain_id": cid,
            "address": address,
            "tx": payload.get("transactionHash"),
            "deployed_at": datetime.now(timezone.utc).replace(microsecond=0)
                                   .isoformat().replace("+00:00", "Z"),
        }
        target = registry_path(network, cid)
        target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        self.registry = address
        return record

    # -- publication ------------------------------------------------------

    def publish(self, document: dict, keypair, *, network: str = "local",
                rpc_url: str = "http://127.0.0.1:8545", private_key: str | None = None,
                registry: str | None = None, confirm: bool = True,
                allow_mainnet: bool = False, **_) -> Publication:
        if not document.get("signature"):
            raise EthereumError("refusing to publish an unsigned manifest")
        key = private_key or os.getenv("ATLAS_EVM_PRIVATE_KEY")
        if not key:
            raise EthereumError(
                "set ATLAS_EVM_PRIVATE_KEY in the operator environment (never in a prompt)"
            )
        self._guard(rpc_url, network, allow_mainnet)
        address = registry or self.registry or load_registry(network)["address"]
        release = release_key(document["release_id"])
        previous = sha256_text(document["previous"]) if document.get("previous") else ZERO32
        args = [
            "0x" + release,
            "0x" + model_commitment(document),
            "0x" + commitment(document),
            "0x" + document["artifact_root"],
            "0x" + previous,
            "0x" + signature_hash(document),
        ]
        sent = self._send(rpc_url, address, PUBLISH_SIGNATURE, args, key)
        tx = sent.get("transactionHash") or sent.get("transaction_hash")
        status = "submitted"
        block = None
        signer = None
        if tx and confirm:
            for _ in range(30):
                receipt = rpc(rpc_url, "eth_getTransactionReceipt", [tx])
                if receipt:
                    status = "confirmed" if receipt.get("status") == "0x1" else "failed"
                    block = int(receipt.get("blockNumber", "0x0"), 16)
                    signer = receipt.get("from")
                    break
                time.sleep(1.0)
        return Publication(
            chain="ethereum", network=network,
            release_id=document["release_id"],
            model_commitment=model_commitment(document),
            manifest_hash=commitment(document),
            artifact_root=document["artifact_root"],
            publisher=signer or address, tx=tx or "", status=status,
            slot=None,
            created_at=datetime.now(timezone.utc).replace(microsecond=0)
                               .isoformat().replace("+00:00", "Z"),
            explorer=None,
            memo={"release_key": release, "registry": address,
                  "signature_hash": signature_hash(document)},
            extra={"registry": address, "block": block},
        )

    def verify_publication(self, tx: str, *, network: str = "local",
                           rpc_url: str = "http://127.0.0.1:8545",
                           registry: str | None = None,
                           document: dict | None = None,
                           allow_mainnet: bool = False, **_) -> dict:
        self._guard(rpc_url, network, allow_mainnet)
        address = registry or self.registry or load_registry(network)["address"]
        receipt = rpc(rpc_url, "eth_getTransactionReceipt", [tx])
        if not receipt:
            return {"ok": False, "reason": "transaction not found or not mined"}
        if receipt.get("status") != "0x1":
            return {"ok": False, "reason": "transaction reverted"}
        matches = []
        for log in receipt.get("logs", []):
            topics = log.get("topics") or []
            if (topics and topics[0] == "0x" + PUBLISHED_TOPIC
                    and log.get("address", "").lower() == address.lower()):
                matches.append(decode_published_log(log))
        if not matches:
            return {"ok": False, "reason": "no Atlas Published event from this registry"}
        event = matches[0]
        result = {
            "ok": True,
            "status": "confirmed",
            "chain": "ethereum",
            "network": network,
            "tx": tx,
            "block": event["block"],
            "registry": address,
            "publisher": event["publisher"],
            "key": event["key"],
            "model_commitment": event["model_commitment"],
            "manifest_hash": event["manifest_hash"],
            "artifact_root": event["artifact_root"],
            "previous": event["previous"],
            "signature_hash": event["signature_hash"],
            "created_at": event["created_at"],
        }
        if document is not None:
            expected = {
                "key": release_key(document["release_id"]),
                "model_commitment": model_commitment(document),
                "manifest_hash": commitment(document),
                "artifact_root": document["artifact_root"],
                "signature_hash": signature_hash(document),
            }
            mismatched = [name for name, value in expected.items()
                          if event.get(name) != value]
            if mismatched:
                return {"ok": False, "reason": "event does not match manifest: "
                                               + ", ".join(mismatched)}
            result["verified_against_manifest"] = True
        return result

    def resolve(self, release_id: str, *, network: str = "local",
                rpc_url: str = "http://127.0.0.1:8545",
                registry: str | None = None) -> dict | None:
        address = registry or self.registry or load_registry(network)["address"]
        key = release_key(release_id)
        data = rpc(rpc_url, "eth_call", [
            {"to": address, "data": encode_call(GET_SELECTOR, key)}, "latest",
        ])
        if not data or data == "0x":
            return None
        decoded = decode_release(data)
        decoded.update({"release_id": release_id, "key": key, "registry": address})
        return decoded

    def known(self, release_id: str, *, rpc_url: str = "http://127.0.0.1:8545",
              registry: str | None = None, network: str = "local") -> bool:
        address = registry or self.registry or load_registry(network)["address"]
        data = rpc(rpc_url, "eth_call", [
            {"to": address, "data": encode_call(KNOWN_SELECTOR, release_key(release_id))},
            "latest",
        ])
        return bool(data and int(data, 16))
