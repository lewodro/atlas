"""Distribution tests: mirrors cannot smuggle bytes past the manifest."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from protocol import distribution, keys, manifest
from protocol.cas import Store


def _signed(tmp: Path, location: dict | None = None) -> tuple[dict, Path]:
    root = tmp / "model"
    root.mkdir()
    (root / "weights.bin").write_bytes(b"real weights" * 100)
    (root / "config.json").write_text('{"layers": 2}', encoding="utf-8")
    doc = manifest.build(
        root, model_id="demo", release="0.1", weights=["weights.bin", "config.json"],
        base_model={"id": "base"}, architecture="tiny", parameters=10,
        quantization="none", license="mit",
        locations=[location] if location else [],
    )
    return manifest.sign(doc, keys.Keypair.generate()), root


class MirrorTests(unittest.TestCase):
    def test_placeholders_and_kinds(self):
        doc = {
            "locations": [
                {"kind": "https", "uri": "https://mirror.test/m/"},
                {"kind": "ipfs", "uri": "ipfs://bafy"},
                {"kind": "hf", "uri": "org/model", "revision": "v1"},
                {"kind": "file", "uri": "file:///tmp/artifacts"},
            ],
        }
        templates = distribution.mirror_templates(doc, gateway="https://gw.test/ipfs")
        self.assertIn("https://mirror.test/m/{path}", templates)
        self.assertIn("https://gw.test/ipfs/bafy/{path}", templates)
        self.assertIn("https://huggingface.co/org/model/resolve/v1/{path}", templates)
        self.assertIn("/tmp/artifacts/{path}", templates)

    def test_fetch_from_file_mirror_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            doc, root = _signed(base)
            mirror = base / "mirror"
            mirror.mkdir()
            for record in doc["weights"]:
                (mirror / record["path"]).write_bytes((root / record["path"]).read_bytes())
            store = Store(base / "cas")
            out = base / "restored"
            result = distribution.fetch(doc, out, store, extra_mirrors=[str(mirror / "{path}")])
            self.assertTrue(result["ok"])
            self.assertEqual((out / "weights.bin").read_bytes(), (root / "weights.bin").read_bytes())

    def test_tampered_mirror_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            doc, root = _signed(base)
            mirror = base / "mirror"
            mirror.mkdir()
            (mirror / "weights.bin").write_bytes(b"evil")
            (mirror / "config.json").write_bytes((root / "config.json").read_bytes())
            store = Store(base / "cas")
            with self.assertRaises(Exception):
                distribution.fetch(doc, base / "restored", store,
                                   extra_mirrors=[str(mirror / "{path}")])

    def test_reconstruct_reports_hash_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            doc, root = _signed(base)
            source = base / "source"
            source.mkdir()
            for record in doc["weights"]:
                (source / record["path"]).write_bytes((root / record["path"]).read_bytes())
            (source / "weights.bin").write_bytes(b"changed")
            with self.assertRaises(distribution.DistributionError):
                distribution.reconstruct(doc, source, base / "out")

    def test_no_locations_is_an_explicit_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            doc, _ = _signed(base)
            with self.assertRaises(distribution.DistributionError):
                distribution.fetch(doc, base / "out", Store(base / "cas"))


if __name__ == "__main__":
    unittest.main()
