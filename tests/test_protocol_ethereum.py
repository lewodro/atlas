"""Ethereum registry unit tests plus a real local-chain integration test."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from protocol import keys, manifest
from protocol.chains import ethereum
from protocol.chains.base import NetworkRefused

# Publicly known Anvil account #0. Local test key only; never use on a real net.
ANVIL_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
ANVIL_RPC = "http://127.0.0.1:8611"


def _doc(tmp: Path) -> tuple[dict, keys.Keypair]:
    root = tmp / "model"
    root.mkdir()
    (root / "weights.bin").write_bytes(b"weights" * 64)
    document = manifest.build(
        root, model_id="atlas-genesis", release="0.1", weights=["weights.bin"],
        base_model={"id": "Qwen/Qwen2.5-1.5B-Instruct"}, architecture="qwen2",
        parameters=1_543_000_000, quantization="4bit", license="apache-2.0",
        created_at="2026-12-15T00:00:00Z",
    )
    keypair = keys.Keypair.generate()
    return manifest.sign(document, keypair), keypair


def _anvil() -> str | None:
    found = shutil.which("anvil")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / "anvil"
    return str(candidate) if candidate.is_file() else None


class AbiTests(unittest.TestCase):
    def test_selectors_match_cast(self):
        cast = ethereum.cast_binary()
        if not cast:
            self.skipTest("cast not installed")
        for signature, expected in (
            ("get(bytes32)", ethereum.GET_SELECTOR),
            (ethereum.PUBLISH_SIGNATURE, ethereum.PUBLISH_SELECTOR),
            ("known(bytes32)", ethereum.KNOWN_SELECTOR),
        ):
            output = subprocess.check_output([cast, "sig", signature], text=True).strip()
            self.assertEqual(output[2:], expected)
        topic = subprocess.check_output(
            [cast, "keccak", "Published(bytes32,bytes32,address,bytes32,bytes32,bytes32,bytes32,uint64)"],
            text=True,
        ).strip()
        self.assertEqual(topic[2:], ethereum.PUBLISHED_TOPIC)

    def test_release_key_is_deterministic_and_full_length(self):
        first = ethereum.release_key("atl-abc")
        second = ethereum.release_key("atl-abc")
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, ethereum.release_key("atl-abd"))

    def test_encode_call(self):
        key = "a" * 64
        self.assertEqual(ethereum.encode_call("8eaa6ac0", key), "0x8eaa6ac0" + key)

    def test_decode_release(self):
        words = ["1" * 64, "2" * 64, "3" * 64, "4" * 64, "5" * 64,
                 "0" * 24 + "ab" * 20, f"{1234:064x}"]
        decoded = ethereum.decode_release("0x" + "".join(words))
        self.assertEqual(decoded["artifact_root"], "3" * 64)
        self.assertEqual(decoded["publisher"], "0x" + "ab" * 20)
        self.assertEqual(decoded["created_at"], 1234)

    def test_published_log_decoding(self):
        log = {
            "address": "0x" + "11" * 20,
            "transactionHash": "0x" + "22" * 32,
            "blockNumber": "0x10",
            "topics": [
                "0x" + ethereum.PUBLISHED_TOPIC,
                "0x" + "33" * 32,
                "0x" + "44" * 32,
                "0x" + "0" * 24 + "55" * 20,
            ],
            "data": "0x" + "".join([
                "66" * 32, "77" * 32, "88" * 32, "99" * 32, f"{5:064x}",
            ]),
        }
        decoded = ethereum.decode_published_log(log)
        self.assertEqual(decoded["key"], "33" * 32)
        self.assertEqual(decoded["model_commitment"], "44" * 32)
        self.assertEqual(decoded["publisher"], "0x" + "55" * 20)
        self.assertEqual(decoded["artifact_root"], "77" * 32)
        self.assertEqual(decoded["block"], 16)


@unittest.skipUnless(_anvil(), "anvil is not installed")
class LocalChainIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.process = subprocess.Popen(
            [_anvil(), "--port", "8611", "--silent"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            try:
                if ethereum.chain_id(ANVIL_RPC) == 31337:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            cls.process.kill()
            raise unittest.SkipTest("anvil did not start")

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        try:
            cls.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.process.kill()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("ATLAS_PROTOCOL_DIR")
        os.environ["ATLAS_PROTOCOL_DIR"] = str(Path(self.tmp.name) / "protocol")
        self.adapter = ethereum.EthereumAdapter()

    def tearDown(self):
        if self.old is None:
            os.environ.pop("ATLAS_PROTOCOL_DIR", None)
        else:
            os.environ["ATLAS_PROTOCOL_DIR"] = self.old
        self.tmp.cleanup()

    def test_deploy_publish_verify_and_resolve(self):
        deployed = self.adapter.deploy(rpc_url=ANVIL_RPC, network="local",
                                       private_key=ANVIL_KEY)
        self.assertTrue(deployed["address"].startswith("0x"))
        document, keypair = _doc(Path(self.tmp.name))
        publication = self.adapter.publish(
            document, keypair, network="local", rpc_url=ANVIL_RPC,
            private_key=ANVIL_KEY, registry=deployed["address"],
        )
        self.assertEqual(publication.status, "confirmed", publication)
        verified = self.adapter.verify_publication(
            publication.tx, network="local", rpc_url=ANVIL_RPC,
            registry=deployed["address"], document=document,
        )
        self.assertTrue(verified["ok"], verified)
        self.assertTrue(verified["verified_against_manifest"])
        stored = self.adapter.resolve(
            document["release_id"], network="local", rpc_url=ANVIL_RPC,
            registry=deployed["address"],
        )
        self.assertEqual(stored["artifact_root"], document["artifact_root"])

        tampered = json.loads(json.dumps(document))
        tampered["artifact_root"] = "0" * 64
        rejected = self.adapter.verify_publication(
            publication.tx, network="local", rpc_url=ANVIL_RPC,
            registry=deployed["address"], document=tampered,
        )
        self.assertFalse(rejected["ok"])


class GuardTests(unittest.TestCase):
    def test_mainnet_chain_id_is_refused(self):
        adapter = ethereum.EthereumAdapter()
        # chain_id() talks to the network; monkeypatch the module function.
        original = ethereum.chain_id
        ethereum.chain_id = lambda url: 1
        try:
            with self.assertRaises(NetworkRefused):
                adapter._guard("http://example", "mainnet", False)
        finally:
            ethereum.chain_id = original


if __name__ == "__main__":
    unittest.main()
