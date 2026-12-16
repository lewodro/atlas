"""Bitcoin commitment adapter tests.

Offline tests cover the OP_RETURN codec, payload signatures, manifest
matching and the mainnet guard against a fake node. The integration test runs
only when bitcoind is installed; it starts a throwaway regtest node with a
raised data-carrier limit, publishes a commitment and verifies it from chain
data.
"""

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
from protocol.chains import bitcoin
from protocol.chains.base import NetworkRefused


class FakeRpc:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[tuple] = []
        self.base_url = "http://fake:18443"
        self.headers = {}

    def with_wallet(self, wallet: str):
        return self

    def call(self, method, params=None):
        self.calls.append((method, params))
        if method not in self.responses:
            raise AssertionError(f"unexpected RPC call: {method}")
        value = self.responses[method]
        return value(params) if callable(value) else value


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


class OpReturnTests(unittest.TestCase):
    def test_round_trip_across_push_encodings(self):
        for size in (1, 20, 75, 76, 255, 256, 300, 520):
            data = bytes((index * 7) % 256 for index in range(size))
            script = bitcoin.op_return_script(data)
            self.assertEqual(script[0], bitcoin.OP_RETURN)
            self.assertEqual(bitcoin.read_op_return(script.hex()), data)

    def test_too_large_is_refused(self):
        with self.assertRaises(bitcoin.BitcoinError):
            bitcoin.op_return_script(b"x" * 521)

    def test_non_nulldata_is_ignored(self):
        self.assertIsNone(bitcoin.read_op_return("76a914" + "00" * 20 + "88ac"))
        self.assertIsNone(bitcoin.read_op_return("6a"))

    def test_truncated_push_is_ignored(self):
        script = bitcoin.op_return_script(b"abcdef").hex()
        self.assertIsNone(bitcoin.read_op_return(script[:-2]))

    def test_standardness_boundary(self):
        self.assertLessEqual(len(bitcoin.op_return_script(b"x" * 81)), 83 + 1)
        self.assertGreater(len(bitcoin.op_return_script(b"x" * 100)), 83)


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.document, self.keypair = _doc(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_payload_verifies_and_matches_manifest(self):
        payload = bitcoin.commitment_payload(self.document, self.keypair)
        self.assertTrue(bitcoin.verify_payload(payload))
        self.assertEqual(payload["rel"], self.document["release_id"])
        self.assertEqual(payload["mh"], manifest.commitment(self.document))
        self.assertEqual(payload["mc"], manifest.model_commitment(self.document))
        self.assertTrue(keys.verify(payload["pub"], payload["msig"],
                                    manifest.signing_payload(self.document)))

    def test_tampered_payload_is_rejected(self):
        payload = bitcoin.commitment_payload(self.document, self.keypair)
        payload["mh"] = "0" * 64
        self.assertFalse(bitcoin.verify_payload(payload))

    def test_payload_fits_one_op_return(self):
        payload = bitcoin.commitment_payload(self.document, self.keypair)
        data = bitcoin.canonical_text(payload).encode()
        self.assertLessEqual(len(data), 520)


class VerifyPublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.document, self.keypair = _doc(Path(self.tmp.name))
        payload = bitcoin.commitment_payload(self.document, self.keypair)
        script = bitcoin.op_return_script(bitcoin.canonical_text(payload).encode()).hex()
        self.raw = {
            "txid": "aa" * 32, "confirmations": 3, "blockhash": "bb" * 32,
            "vout": [
                {"value": 0.0, "scriptPubKey": {"type": "nulldata", "hex": script}},
                {"value": 0.5, "scriptPubKey": {"type": "witness_v0_keyhash",
                                                "address": "bcrt1qexample"}},
            ],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _rpc(self, chain="regtest", raw=None):
        return FakeRpc({
            "getblockchaininfo": {"chain": chain},
            "getrawtransaction": raw if raw is not None else self.raw,
        })

    def test_valid_commitment(self):
        result = bitcoin.BitcoinAdapter(rpc=self._rpc()).verify_publication(
            "aa" * 32, network="regtest", document=self.document,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["confirmations"], 3)
        self.assertTrue(result["verified_against_manifest"])

    def test_manifest_mismatch_is_reported(self):
        tampered = json.loads(json.dumps(self.document))
        tampered["artifact_root"] = "0" * 64
        result = bitcoin.BitcoinAdapter(rpc=self._rpc()).verify_publication(
            "aa" * 32, network="regtest", document=tampered,
        )
        self.assertFalse(result["ok"])
        self.assertIn("does not match", result["reason"])

    def test_missing_payload_is_reported(self):
        raw = json.loads(json.dumps(self.raw))
        raw["vout"][0]["scriptPubKey"]["hex"] = "6a0b6e6f742061746c6173206a736f6e"
        result = bitcoin.BitcoinAdapter(rpc=self._rpc(raw=raw)).verify_publication(
            "aa" * 32, network="regtest",
        )
        self.assertFalse(result["ok"])

    def test_node_on_wrong_chain_is_refused(self):
        with self.assertRaises(bitcoin.BitcoinError):
            bitcoin.BitcoinAdapter(rpc=self._rpc(chain="main")).verify_publication(
                "aa" * 32, network="regtest",
            )

    def test_mainnet_is_refused_without_approval(self):
        old = os.environ.pop("ATLAS_ALLOW_MAINNET", None)
        try:
            with self.assertRaises(NetworkRefused):
                bitcoin.BitcoinAdapter(rpc=self._rpc(chain="main")).verify_publication(
                    "aa" * 32, network="mainnet",
                )
        finally:
            if old is not None:
                os.environ["ATLAS_ALLOW_MAINNET"] = old


def _bitcoind() -> str | None:
    return shutil.which("bitcoind")


@unittest.skipUnless(_bitcoind(), "bitcoind is not installed")
class RegtestIntegrationTests(unittest.TestCase):
    """A real regtest node, a real transaction, real confirmations."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.datadir = Path(cls.tmp.name) / "bitcoin"
        cls.datadir.mkdir()
        cls.port = 18479
        cls.process = subprocess.Popen([
            _bitcoind(), f"-datadir={cls.datadir}", "-regtest", "-daemon=0",
            f"-rpcport={cls.port}", "-rpcuser=atlas", "-rpcpassword=atlas-test",
            "-fallbackfee=0.0002", "-txindex=1", "-datacarrier=1",
            "-datacarriersize=1000", "-listen=0",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.rpc = bitcoin.BitcoinRpc(f"http://127.0.0.1:{cls.port}",
                                     user="atlas", password="atlas-test")
        for _ in range(60):
            try:
                cls.rpc.call("getblockchaininfo")
                break
            except bitcoin.BitcoinError:
                time.sleep(0.25)
        else:
            raise unittest.SkipTest("regtest bitcoind did not start")
        cls.rpc.call("createwallet", ["atlas-test"])
        cls.rpc = cls.rpc.with_wallet("atlas-test")
        address = cls.rpc.call("getnewaddress", [])
        cls.rpc.call("generatetoaddress", [101, address])

    @classmethod
    def tearDownClass(cls):
        try:
            cls.rpc.call("stop")
        except Exception:
            pass
        cls.process.wait(timeout=30)
        cls.tmp.cleanup()

    def test_publish_and_verify_from_chain_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            document, keypair = _doc(Path(tmp))
            adapter = bitcoin.BitcoinAdapter(rpc=self.rpc)
            publication = adapter.publish(document, keypair, network="regtest",
                                          mine=True)
            self.assertEqual(publication.status, "confirmed", publication)
            self.assertTrue(publication.tx)
            verified = adapter.verify_publication(
                publication.tx, network="regtest", document=document,
            )
            self.assertTrue(verified["ok"], verified)
            self.assertGreaterEqual(verified["confirmations"], 1)
            self.assertTrue(verified["verified_against_manifest"])

    def test_default_policy_would_reject_the_memo(self):
        with tempfile.TemporaryDirectory() as tmp:
            document, keypair = _doc(Path(tmp))
            payload = bitcoin.commitment_payload(document, keypair)
            data = bitcoin.canonical_text(payload).encode()
            self.assertGreater(len(data) + 2, bitcoin.MAX_STANDARD_DATA)


if __name__ == "__main__":
    unittest.main()
