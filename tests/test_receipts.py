"""Execution receipts commit to hashes and verify locally.

The tests care about three properties: the signature covers every field, a
receipt never contains the content it describes, and a receipt is only
accepted for the model it names.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from protocol import keys, manifest, receipts


def _model(tmp: Path) -> dict:
    root = tmp / "model"
    root.mkdir(parents=True)
    (root / "weights.bin").write_bytes(b"weights" * 64)
    document = manifest.build(
        root, model_id="atlas-genesis", release="0.1", weights=["weights.bin"],
        base_model={"id": "Qwen/Qwen2.5-1.5B-Instruct"}, architecture="qwen2",
        parameters=1_543_000_000, quantization="4bit", license="apache-2.0",
        created_at="2026-12-15T00:00:00Z",
    )
    return manifest.sign(document, keys.Keypair.generate())


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.model = _model(Path(self.tmp.name))
        self.keypair = keys.Keypair.generate()

    def tearDown(self):
        self.tmp.cleanup()

    def _receipt(self, **overrides):
        fields = dict(
            model=self.model, keypair=self.keypair,
            input_hash=receipts.hash_value("what is 2+2?"),
            output_hash=receipts.hash_value("4"),
            tool_calls=[{"name": "calculator",
                         "arguments_hash": receipts.hash_value({"expr": "2+2"}),
                         "result_hash": receipts.hash_value("4")}],
        )
        fields.update(overrides)
        return receipts.build(**fields)

    def test_round_trip(self):
        signed = receipts.sign(self._receipt(), self.keypair)
        result = receipts.verify_receipt(signed, self.model)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["matches_manifest"])
        self.assertEqual(result["attestation"], "self-signed")

    def test_content_never_appears(self):
        signed = receipts.sign(self._receipt(), self.keypair)
        text = receipts.to_json(signed)
        self.assertNotIn("what is 2+2?", text)
        self.assertNotIn('"expr"', text)
        self.assertIn(signed["execution"]["input_sha256"], text)

    def test_every_field_is_signed(self):
        signed = receipts.sign(self._receipt(), self.keypair)
        for path in (("execution", "output_sha256"), ("model", "release_id"),
                     ("agent", "id"), ("receipt_id",)):
            tampered = json.loads(json.dumps(signed))
            target = tampered
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = "changed"
            self.assertFalse(receipts.verify_receipt(tampered)["ok"], path)

    def test_wrong_model_is_rejected(self):
        other = _model(Path(self.tmp.name) / "other")
        signed = receipts.sign(self._receipt(), self.keypair)
        result = receipts.verify_receipt(signed, other)
        self.assertFalse(result["ok"])
        self.assertIn("different model", result["reason"])

    def test_unsigned_and_bad_signature_are_rejected(self):
        self.assertFalse(receipts.verify_receipt(self._receipt())["ok"])
        signed = receipts.sign(self._receipt(), self.keypair)
        signed["signature"]["value"] = keys.Keypair.generate().signature_b64(b"x")
        self.assertFalse(receipts.verify_receipt(signed)["ok"])

    def test_status_rules(self):
        with self.assertRaises(receipts.ReceiptError):
            self._receipt(output_hash=None)
        with self.assertRaises(receipts.ReceiptError):
            self._receipt(status="error", output_hash=None)
        error = self._receipt(status="error", output_hash=None, error="tool crashed")
        self.assertTrue(receipts.verify_receipt(
            receipts.sign(error, self.keypair))["ok"])

    def test_hashes_must_be_hex_sha256(self):
        with self.assertRaises(receipts.ReceiptError):
            self._receipt(input_hash="not-a-hash")
        with self.assertRaises(receipts.ReceiptError):
            self._receipt(tool_calls=[{"name": "x", "arguments_hash": "XYZ"}])

    def test_file_hash_matches_hashlib(self):
        import hashlib
        target = Path(self.tmp.name) / "blob.bin"
        target.write_bytes(b"0123456789" * 1000)
        self.assertEqual(receipts.hash_file(target),
                         hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
