"""Tests for canonical hashing, Merkle commitments and signed manifests."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from protocol import canonical, cas, encoding, keys, manifest


class CanonicalTests(unittest.TestCase):
    def test_key_order_and_whitespace_are_deterministic(self):
        a = canonical.canonical_text({"b": 1, "a": [True, None, "x"]})
        b = canonical.canonical_text({"a": [True, None, "x"], "b": 1})
        self.assertEqual(a, b)
        self.assertEqual(a, '{"a":[true,null,"x"],"b":1}')

    def test_unicode_is_utf8_without_escapes(self):
        self.assertEqual(canonical.canonical_text({"name": "café"}), '{"name":"café"}')

    def test_floats_are_rejected(self):
        with self.assertRaises(canonical.CanonicalError):
            canonical.canonical_bytes({"loss": 1.5})

    def test_unsafe_integers_are_rejected(self):
        with self.assertRaises(canonical.CanonicalError):
            canonical.canonical_bytes({"value": 2**60})

    def test_unsupported_types_are_rejected(self):
        with self.assertRaises(canonical.CanonicalError):
            canonical.canonical_bytes({"value": object()})

    def test_streaming_hash_matches_hashlib(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blob"
            payload = os.urandom(3 * 1024 * 1024 + 7)
            path.write_bytes(payload)
            self.assertEqual(canonical.sha256_file(path, chunk_size=4096),
                             hashlib.sha256(payload).hexdigest())


class MerkleTests(unittest.TestCase):
    def test_empty_root_is_domain_separated(self):
        self.assertEqual(canonical.merkle_root([]), canonical.EMPTY_MERKLE_ROOT)

    def test_root_is_order_sensitive(self):
        self.assertNotEqual(canonical.merkle_root([b"a", b"b"]),
                            canonical.merkle_root([b"b", b"a"]))

    def test_proofs_verify_for_odd_and_even_trees(self):
        for count in range(1, 9):
            leaves = [f"leaf-{i}".encode() for i in range(count)]
            root = canonical.merkle_root(leaves)
            for index, leaf in enumerate(leaves):
                proof = canonical.merkle_proof(leaves, index)
                self.assertTrue(canonical.verify_merkle_proof(leaf, proof, root))
                self.assertFalse(canonical.verify_merkle_proof(b"other", proof, root))

    def test_proof_rejects_tampered_step(self):
        leaves = [b"a", b"b", b"c", b"d"]
        root = canonical.merkle_root(leaves)
        proof = canonical.merkle_proof(leaves, 1)
        proof[0]["side"] = "left" if proof[0]["side"] == "right" else "right"
        self.assertFalse(canonical.verify_merkle_proof(b"b", proof, root))

    def test_artifact_root_ignores_input_order(self):
        records = [
            {"path": "b.bin", "size": 2, "sha256": "b" * 64},
            {"path": "a.bin", "size": 1, "sha256": "a" * 64},
        ]
        self.assertEqual(canonical.artifact_root(records),
                         canonical.artifact_root(list(reversed(records))))


class EncodingTests(unittest.TestCase):
    def test_base58_roundtrip(self):
        for payload in (b"", b"\x00", b"\x00\x00\x01", os.urandom(32)):
            self.assertEqual(encoding.b58decode(encoding.b58encode(payload)), payload)

    def test_base58_known_value(self):
        self.assertEqual(encoding.b58encode(b"\x00\x00\x01"), "112")


class KeyTests(unittest.TestCase):
    def test_generate_sign_verify_and_reload(self):
        keypair = keys.Keypair.generate()
        message = b"atlas"
        signature = keypair.signature_b64(message)
        self.assertTrue(keys.verify(keypair.public_key, signature, message))
        self.assertFalse(keys.verify(keypair.public_key, signature, b"other"))
        self.assertEqual(keypair.key_id, keys.key_id(keypair.public_bytes))

    def test_key_files_are_private_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            keypair = keys.Keypair.generate()
            path = keypair.save("publisher", Path(tmp))
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                keypair.save("publisher", Path(tmp))
            loaded = keys.Keypair.load("publisher", Path(tmp))
            self.assertEqual(loaded.public_key, keypair.public_key)

    def test_loose_permissions_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = keys.Keypair.generate().save("loose", Path(tmp))
            os.chmod(path, 0o644)
            with self.assertRaises(PermissionError):
                keys.Keypair.load("loose", Path(tmp))


def _model_dir(tmp: Path) -> Path:
    root = tmp / "model"
    root.mkdir()
    (root / "model-00001.safetensors").write_bytes(b"weights-one" * 100)
    (root / "model-00002.safetensors").write_bytes(b"weights-two" * 50)
    (root / "config.json").write_text('{"architectures":["Tiny"]}', encoding="utf-8")
    (root / "tokenizer.json").write_text('{"version":"1"}', encoding="utf-8")
    adapter = root / "adapter"
    adapter.mkdir()
    (adapter / "adapters.safetensors").write_bytes(b"lora" * 20)
    return root


class ManifestTests(unittest.TestCase):
    def build(self, root: Path) -> dict:
        return manifest.build(
            root,
            model_id="atlas-genesis",
            release="0.1.0",
            weights=["model-00001.safetensors", "model-00002.safetensors",
                     "config.json", "tokenizer.json"],
            adapters=["adapter/adapters.safetensors"],
            base_model={"id": "Qwen/Qwen2.5-1.5B-Instruct", "revision": "main",
                        "license": "apache-2.0"},
            architecture="qwen2",
            parameters=1_543_000_000,
            quantization="4bit",
            license="apache-2.0",
            locations=[{"kind": "local", "uri": "file:///models/atlas-genesis"}],
            dataset_commitment="d" * 64,
            evaluation_commitment="e" * 64,
            created_at="2026-12-15T00:00:00Z",
        )

    def test_build_sign_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            doc = self.build(root)
            keypair = keys.Keypair.generate()
            signed = manifest.sign(doc, keypair)
            result = manifest.verify_manifest(signed, root)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["signed"])
            self.assertEqual(result["artifact_root"], doc["artifact_root"])
            self.assertEqual(manifest.commitment(signed),
                             canonical.sha256_bytes(manifest.signing_payload(signed)))

    def test_extras_are_committed_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            (root / "model-card.md").write_text("# card\n", encoding="utf-8")
            doc = manifest.build(
                root, model_id="atlas-genesis", release="0.1.0",
                weights=["model-00001.safetensors"],
                extras=["model-card.md"],
                base_model={"id": "base", "revision": "main", "license": "apache-2.0"},
                architecture="qwen2", parameters=1000, quantization="4bit",
                license="apache-2.0",
            )
            self.assertEqual([record["path"] for record in doc["extras"]],
                             ["model-card.md"])
            self.assertEqual(doc["artifact_root"],
                             canonical.artifact_root([*doc["weights"], *doc["extras"]]))
            signed = manifest.sign(doc, keys.Keypair.generate())
            self.assertTrue(manifest.verify_artifacts(signed, root)["ok"])
            (root / "model-card.md").write_text("# tampered\n", encoding="utf-8")
            result = manifest.verify_artifacts(signed, root)
            self.assertFalse(result["ok"])
            self.assertIn("model-card.md", result["reason"])

    def test_one_byte_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            signed = manifest.sign(self.build(root), keys.Keypair.generate())
            self.assertTrue(manifest.verify_artifacts(signed, root)["ok"])
            target = root / "model-00002.safetensors"
            data = bytearray(target.read_bytes())
            data[0] ^= 0x01
            target.write_bytes(bytes(data))
            result = manifest.verify_artifacts(signed, root)
            self.assertFalse(result["ok"])
            self.assertIn("hash mismatch", result["reason"])

    def test_tampered_metadata_breaks_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            signed = manifest.sign(self.build(root), keys.Keypair.generate())
            signed["license"] = "proprietary"
            self.assertFalse(manifest.verify_signature(signed))
            self.assertFalse(manifest.verify_manifest(signed)["ok"])

    def test_unsigned_manifest_fails_strict_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            result = manifest.verify_manifest(self.build(root), root)
            self.assertFalse(result["ok"])
            self.assertIn("unsigned", result["reason"])

    def test_release_id_binds_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            first = self.build(root)
            (root / "model-00001.safetensors").write_bytes(b"different")
            second = manifest.build(
                root, model_id="atlas-genesis", release="0.1.0",
                weights=["model-00001.safetensors", "model-00002.safetensors",
                         "config.json", "tokenizer.json"],
                adapters=["adapter/adapters.safetensors"],
                base_model=first["base_model"], architecture="qwen2",
                parameters=1, quantization="4bit", license="apache-2.0",
                created_at="2026-12-15T00:00:00Z",
            )
            self.assertNotEqual(first["release_id"], second["release_id"])

    def test_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            with self.assertRaises(manifest.ManifestError):
                manifest.entry(root, "../outside")

    def test_dump_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            signed = manifest.sign(self.build(root), keys.Keypair.generate())
            path = manifest.dump(signed, Path(tmp) / "manifest.json")
            self.assertEqual(manifest.load(path), signed)


class StoreTests(unittest.TestCase):
    def test_add_and_materialize(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _model_dir(Path(tmp))
            signed = manifest.sign(manifest.build(
                root, model_id="m", release="1", weights=["model-00001.safetensors"],
                base_model={}, architecture="x", parameters=1, quantization="none",
                license="mit",
            ), keys.Keypair.generate())
            store = cas.Store(Path(tmp) / "cas")
            for record in [*signed["weights"], *signed["adapters"]]:
                store.add_file(root / record["path"])
            out = Path(tmp) / "restored"
            result = store.materialize(signed, out)
            self.assertTrue(result["ok"])
            self.assertEqual((out / "model-00001.safetensors").read_bytes(),
                             (root / "model-00001.safetensors").read_bytes())
            self.assertTrue(manifest.verify_artifacts(signed, out)["ok"])

    def test_corrupt_object_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "blob"
            source.write_bytes(b"payload")
            store = cas.Store(Path(tmp) / "cas")
            digest, _ = store.add_file(source)
            store.path_for(digest).write_bytes(b"tampered")
            self.assertFalse(store.has(digest))
            with self.assertRaises(cas.StoreError):
                store.open(digest)

    def test_download_with_wrong_hash_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "blob"
            source.write_bytes(b"payload")
            store = cas.Store(Path(tmp) / "cas")
            with self.assertRaises(cas.StoreError):
                store.fetch("0" * 64, source.as_uri())


if __name__ == "__main__":
    unittest.main()
