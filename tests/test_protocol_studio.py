"""Studio and doctor read real state and never expose private keys."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from protocol import keys, manifest, paths, receipts, studio
from protocol.payments.models import Verification
from protocol.payments.store import InvoiceStore
from protocol.registry import Registry


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("ATLAS_PROTOCOL_DIR")
        os.environ["ATLAS_PROTOCOL_DIR"] = str(Path(self.tmp.name) / "protocol")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("ATLAS_PROTOCOL_DIR", None)
        else:
            os.environ["ATLAS_PROTOCOL_DIR"] = self.old
        self.tmp.cleanup()

    def _release(self) -> tuple[dict, keys.Keypair]:
        root = Path(self.tmp.name) / "model"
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

    def test_empty_state_is_honest(self):
        data = studio.overview()
        self.assertFalse(data["fixtures"])
        self.assertEqual(data["manifests"], [])
        self.assertEqual(data["publications"], [])
        self.assertEqual(data["invoices"], [])
        self.assertEqual(data["receipts"], [])
        self.assertIn("checks", data["doctor"])
        names = {row["name"] for row in data["doctor"]["checks"]}
        self.assertIn("protocol dir", names)

    def test_populated_state_and_no_secret_leak(self):
        document, keypair = self._release()
        keypair.save("publisher", paths.key_dir())
        Registry().add_manifest(document)
        Registry().add_publication({
            "chain": "solana", "network": "localnet",
            "release_id": document["release_id"], "tx": "sig-demo",
            "status": "confirmed", "publisher": keypair.address,
            "manifest_hash": manifest.commitment(document),
            "model_commitment": manifest.model_commitment(document),
            "artifact_root": document["artifact_root"],
        })
        invoice = InvoiceStore(paths.payments_db()).create(
            service="inference", amount=1000, asset="SOL", network="solana-devnet",
            pay_to=keypair.address,
        )
        InvoiceStore(paths.payments_db()).record_settlement(
            invoice.id, Verification(amount=1000, asset="SOL", pay_to=keypair.address),
            "solana-devnet", "sig-1",
        )
        receipt = receipts.sign(receipts.build(
            model=document, keypair=keypair,
            input_hash=receipts.hash_value("in"), output_hash=receipts.hash_value("out"),
        ), keypair)
        (paths.receipts_dir() / "one.json").write_text(receipts.to_json(receipt))

        data = studio.overview()
        text = json.dumps(data)
        self.assertEqual(len(data["keys"]), 1)
        self.assertEqual(data["keys"][0]["address"], keypair.address)
        self.assertEqual(data["keys"][0]["mode"], "0o600")
        self.assertEqual(data["manifests"][0]["release_id"], document["release_id"])
        self.assertTrue(data["manifests"][0]["signature_valid"])
        self.assertEqual(data["publications"][0]["tx"], "sig-demo")
        self.assertEqual(data["invoices"][0]["status"], "paid")
        self.assertEqual(data["receipts"][0]["receipt_id"], receipt["receipt_id"])
        self.assertNotIn("BEGIN PRIVATE KEY", text)
        self.assertNotIn(keypair.signature_b64(b"x"), text)

    def test_loose_key_permissions_are_reported(self):
        keypair = keys.Keypair.generate()
        path = keypair.save("loose", paths.key_dir())
        os.chmod(path, 0o644)
        row = studio.keys()[0]
        self.assertFalse(row["ok"])
        self.assertIn("permissions", row["problem"])
        report = studio.doctor()
        self.assertTrue(any(check["status"] == "fail" for check in report["checks"]))
        self.assertFalse(report["ok"])

    def test_unreachable_chain_is_a_warning_not_a_crash(self):
        result = studio.doctor(chain="solana", network="localnet",
                               rpc_url="http://127.0.0.1:9")
        probe = [check for check in result["checks"] if check["name"] == "solana rpc"][0]
        self.assertEqual(probe["status"], "warn")


if __name__ == "__main__":
    unittest.main()
