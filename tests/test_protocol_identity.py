"""Atlas ID tests: signed identity, versioning and payment-key proofs."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from protocol import atlas_id, keys

ANVIL_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"


def _cast() -> str | None:
    found = shutil.which("cast")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / "cast"
    return str(candidate) if candidate.is_file() else None


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.key = keys.Keypair.generate()

    def test_create_and_verify(self):
        document = atlas_id.create(
            self.key, "Atlas Demo Agent", capabilities=["tool-calling", "payments"],
            services=[{"id": "inference", "type": "http", "endpoint": "https://example.test/v1",
                       "price": {"amount": 1000, "asset": "USDC", "network": "solana"}}],
        )
        result = atlas_id.verify(document)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["agent_id"], document["agent_id"])
        self.assertTrue(document["did"].startswith("did:key:z"))
        self.assertEqual(document["version"], 1)
        self.assertIsNone(document["previous"])

    def test_tampering_breaks_the_signature(self):
        document = atlas_id.create(self.key, "Agent")
        document["display_name"] = "Someone Else"
        self.assertFalse(atlas_id.verify_document(document))
        self.assertFalse(atlas_id.verify(document)["ok"])

    def test_agent_id_is_derived_not_chosen(self):
        document = atlas_id.create(self.key, "Agent", created_at="2026-12-15T00:00:00Z")
        clone = copy.deepcopy(document)
        clone["agent_id"] = "atlas:agent:chosen"
        self.assertFalse(atlas_id.verify(clone)["ok"])

    def test_other_key_cannot_sign_an_update(self):
        document = atlas_id.create(self.key, "Agent")
        with self.assertRaises(atlas_id.IdentityError):
            atlas_id.update(document, keys.Keypair.generate(), display_name="Hijacked")

    def test_update_links_versions(self):
        document = atlas_id.create(self.key, "Agent")
        updated = atlas_id.update(document, self.key, display_name="Agent v2")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["agent_id"], document["agent_id"])
        self.assertEqual(len(updated["previous"]), 64)
        self.assertTrue(atlas_id.verify(updated)["ok"])

    def test_solana_payment_is_bound_to_the_identity_key(self):
        document = atlas_id.create(self.key, "Agent")
        linked = atlas_id.add_solana_payment(document, self.key)
        result = atlas_id.verify(linked, require_payment_proofs=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["payments"][0]["address"], self.key.address)
        self.assertTrue(result["payments"][0]["ok"])

        forged = copy.deepcopy(linked)
        forged["payments"][0]["address"] = keys.Keypair.generate().address
        forged = atlas_id._sign(forged, self.key)
        self.assertFalse(atlas_id.verify(forged, require_payment_proofs=True)["ok"])

    def test_service_price_must_be_integer(self):
        document = atlas_id.create(self.key, "Agent")
        updated = copy.deepcopy(document)
        updated["services"] = [{"id": "x", "price": {"amount": 1.5}}]
        with self.assertRaises(atlas_id.IdentityError):
            atlas_id.validate(updated)
        from protocol.canonical import CanonicalError
        with self.assertRaises(CanonicalError):
            atlas_id._sign(updated, self.key)

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            import os
            old = os.environ.get("ATLAS_PROTOCOL_DIR")
            os.environ["ATLAS_PROTOCOL_DIR"] = tmp
            try:
                document = atlas_id.create(self.key, "Agent")
                path = atlas_id.save(document)
                self.assertTrue(path.is_file())
                loaded = atlas_id.load(document["agent_id"])
                self.assertEqual(loaded, document)
            finally:
                if old is None:
                    os.environ.pop("ATLAS_PROTOCOL_DIR", None)
                else:
                    os.environ["ATLAS_PROTOCOL_DIR"] = old


@unittest.skipUnless(_cast(), "cast is not installed")
class Eip191Tests(unittest.TestCase):
    def test_ethereum_address_proof(self):
        key = keys.Keypair.generate()
        document = atlas_id.create(key, "Agent", created_at="2026-12-15T00:00:00Z")
        cast = _cast()
        address = subprocess.check_output(
            [cast, "wallet", "address", "--private-key", ANVIL_KEY], text=True
        ).strip()
        statement = atlas_id.payment_statement(document["agent_id"], "ethereum", address)
        signature = subprocess.check_output(
            [cast, "wallet", "sign", "--private-key", ANVIL_KEY, statement], text=True
        ).strip()
        linked = atlas_id.add_eip191_payment(document, key, address, signature)
        result = atlas_id.verify(linked, require_payment_proofs=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["payments"][0]["type"], "eip191")

    def test_wrong_signature_does_not_verify(self):
        key = keys.Keypair.generate()
        document = atlas_id.create(key, "Agent", created_at="2026-12-15T00:00:00Z")
        cast = _cast()
        address = subprocess.check_output(
            [cast, "wallet", "address", "--private-key", ANVIL_KEY], text=True
        ).strip()
        statement = "a different statement"
        signature = subprocess.check_output(
            [cast, "wallet", "sign", "--private-key", ANVIL_KEY, statement], text=True
        ).strip()
        linked = atlas_id.add_eip191_payment(document, key, address, signature)
        self.assertFalse(atlas_id.verify(linked, require_payment_proofs=True)["ok"])


if __name__ == "__main__":
    unittest.main()
