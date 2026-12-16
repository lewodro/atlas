"""Offline tests for the Solana adapter.

No devnet calls here: transaction serialization, memo payloads and chunk
reconstruction are deterministic and must be correct before anything is
broadcast.
"""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from protocol import keys, manifest
from protocol.chains import solana
from protocol.chains.base import NetworkRefused


def _document(tmp: Path) -> tuple[dict, keys.Keypair]:
    root = tmp / "model"
    root.mkdir()
    (root / "weights.bin").write_bytes(b"learned-weights" * 32)
    doc = manifest.build(
        root, model_id="atlas-genesis", release="0.1",
        weights=["weights.bin"], base_model={"id": "Qwen/Qwen2.5-1.5B-Instruct"},
        architecture="qwen2", parameters=1_543_000_000, quantization="4bit",
        license="apache-2.0", created_at="2026-12-15T00:00:00Z",
    )
    keypair = keys.Keypair.generate()
    return manifest.sign(doc, keypair), keypair


class TransactionTests(unittest.TestCase):
    def test_build_and_parse_roundtrip(self):
        keypair = keys.Keypair.generate()
        blockhash = "11111111111111111111111111111111"
        memo = b"atlas:test"
        built = solana.build_transaction(keypair, blockhash, memo)
        self.assertLessEqual(built["size"], 1232)
        parsed = solana.parse_transaction(built["raw"])
        self.assertEqual(len(parsed["signatures"]), 1)
        self.assertEqual(parsed["signatures"][0], keypair.sign(parsed["message"]))
        self.assertEqual(parsed["instructions"][0]["program_id"], solana.MEMO_PROGRAM_ID)
        self.assertEqual(parsed["instructions"][0]["data"], memo)
        self.assertEqual(parsed["keys"][0], keypair.public_bytes)

    def test_shortvec_boundaries(self):
        for value in (0, 1, 127, 128, 255, 16384, 1_000_000):
            encoded = solana._shortvec(value)
            decoded, offset = solana._read_shortvec(encoded, 0)
            self.assertEqual((decoded, offset), (value, len(encoded)))

    def test_memo_size_limit(self):
        adapter = solana.SolanaAdapter(rpc=object())
        keypair = keys.Keypair.generate()
        with self.assertRaises(solana.SolanaError):
            adapter.send_memo(keypair, "x" * 901, confirm=False)


class CommitmentMemoTests(unittest.TestCase):
    def test_memo_signs_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, keypair = _document(Path(tmp))
            payload = solana.commitment_memo(doc, keypair)
            self.assertTrue(solana.verify_commitment_memo(payload))
            self.assertEqual(payload["release_id"], doc["release_id"])
            self.assertEqual(len(solana.canonical_text(payload).encode()), len(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()))

    def test_tampered_memo_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, keypair = _document(Path(tmp))
            payload = solana.commitment_memo(doc, keypair)
            payload["artifact_root"] = "0" * 64
            self.assertFalse(solana.verify_commitment_memo(payload))

    def test_unsigned_manifest_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, keypair = _document(Path(tmp))
            document = dict(doc)
            document["signature"] = None
            with self.assertRaises(solana.SolanaError):
                solana.SolanaAdapter(rpc=object()).publish(document, keypair)


class InsсriptionTests(unittest.TestCase):
    def test_plan_and_reconstruct(self):
        data = bytes(range(256)) * 8  # 2048 bytes -> 4 chunks
        plan = solana.plan_inscription(
            data, release_id="atl-demo", model_commitment="m" * 64,
            publisher="publisher", chunk_bytes=512,
        )
        self.assertEqual(plan["count"], 4)
        self.assertEqual(solana.sha256_bytes(data), plan["inscription_id"])
        rebuilt = solana.reconstruct_inscription(plan["chunks"], plan["inscription_id"])
        self.assertEqual(rebuilt["data"], data)

    def test_chunk_is_small_enough_for_a_transaction(self):
        plan = solana.plan_inscription(
            b"x" * 4096, release_id="r", model_commitment="m" * 64,
            publisher="p",
        )
        keypair = keys.Keypair.generate()
        for memo in plan["chunks"]:
            built = solana.build_transaction(
                keypair, "11111111111111111111111111111111", memo.encode()
            )
            self.assertLessEqual(built["size"], 1232)

    def test_one_changed_chunk_is_rejected(self):
        data = b"a" * 1024
        plan = solana.plan_inscription(
            data, release_id="r", model_commitment="m" * 64, publisher="p",
        )
        memos = list(plan["chunks"])
        raw = memos[0].split(":")
        chunk = bytearray(base64.b64decode(raw[-1]))
        chunk[0] ^= 0x01
        raw[-1] = base64.b64encode(bytes(chunk)).decode()
        memos[0] = ":".join(raw)
        with self.assertRaises(solana.SolanaError):
            solana.reconstruct_inscription(memos, plan["inscription_id"])

    def test_missing_chunk_is_rejected(self):
        plan = solana.plan_inscription(
            b"b" * 1024, release_id="r", model_commitment="m" * 64, publisher="p",
        )
        with self.assertRaises(solana.SolanaError):
            solana.reconstruct_inscription(plan["chunks"][:-1], plan["inscription_id"])

    def test_wrong_inscription_id_is_rejected(self):
        plan = solana.plan_inscription(
            b"c" * 100, release_id="r", model_commitment="m" * 64, publisher="p",
        )
        with self.assertRaises(solana.SolanaError):
            solana.reconstruct_inscription(plan["chunks"], "0" * 64)


class NetworkGuardTests(unittest.TestCase):
    def test_mainnet_is_refused_by_default(self):
        with self.assertRaises(NetworkRefused):
            solana.rpc_for("mainnet-beta")

    def test_devnet_url(self):
        rpc = solana.rpc_for("devnet")
        self.assertIn("devnet", rpc.url)

    def test_unknown_network(self):
        with self.assertRaises(solana.SolanaError):
            solana.rpc_for("nope")


if __name__ == "__main__":
    unittest.main()


class IndexAndRetryTests(unittest.TestCase):
    def test_index_is_signed_by_the_publisher_address(self):
        keypair = keys.Keypair.generate()
        plan = solana.plan_inscription(
            b"payload" * 50, release_id="rel-1", model_commitment="m" * 64,
            publisher=keypair.address,
        )
        index = solana.sign_index(plan, keypair)
        body = {k: v for k, v in index.items() if k != "sig"}
        self.assertTrue(keys.verify_address(keypair.address, index["sig"],
                                           solana.canonical_bytes(body)))
        other = keys.Keypair.generate()
        self.assertFalse(keys.verify_address(other.address, index["sig"],
                                            solana.canonical_bytes(body)))

    def test_index_has_no_redundant_fields(self):
        plan = solana.plan_inscription(
            b"abc" * 10, release_id="r", model_commitment="m" * 64, publisher="p"
        )
        index = plan["index"]
        self.assertEqual(index["id"], plan["inscription_id"])
        self.assertEqual(index["n"], plan["count"])
        chunks = [base64.b64decode(memo.split(":")[-1]) for memo in plan["chunks"]]
        self.assertEqual(index["root"], solana.merkle_root(chunks))
        self.assertNotIn("sha256", index)
        self.assertNotIn("inscription_id", index)

    def test_identical_duplicate_chunks_are_idempotent(self):
        plan = solana.plan_inscription(
            b"z" * 700, release_id="r", model_commitment="m" * 64, publisher="p"
        )
        memos = list(plan["chunks"]) + list(plan["chunks"])
        rebuilt = solana.reconstruct_inscription(memos, plan["inscription_id"])
        self.assertEqual(rebuilt["data"], b"z" * 700)

    def test_conflicting_duplicate_chunk_is_rejected(self):
        plan = solana.plan_inscription(
            b"z" * 700, release_id="r", model_commitment="m" * 64, publisher="p"
        )
        parts = plan["chunks"][0].split(":")
        parts[-1] = base64.b64encode(b"other" * 20).decode()
        with self.assertRaises(solana.SolanaError):
            solana.reconstruct_inscription(
                plan["chunks"] + [":".join(parts)], plan["inscription_id"]
            )
