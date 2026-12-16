"""The tiny on-chain model must round-trip byte for byte.

A reconstruction from chain memos is only meaningful if re-encoding the parsed
tensors reproduces the exact artifact that was hashed and signed. These tests
fix that property, the tamper detection around it, and the arithmetic of
``predict`` against a hand-computed network.
"""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path

from protocol import tiny_model

ARTIFACT = Path.home() / "devAI" / "atlas-training" / "artifacts" / \
    "atlas-genesis-tiny-0.1.atltiny"


def _synthetic(path: Path) -> Path:
    """A 2-input, 1-hidden-unit network with known weights."""
    header = {
        "schema": tiny_model.SCHEMA,
        "name": "test-tiny",
        "arch": "mlp",
        "input": 2,
        "hidden": 1,
        "classes": 2,
        "dtype": "int8",
        "shapes": {"w1": [2, 1], "b1": [1], "w2": [1, 2], "b2": [2]},
        "scales": {"w1": 0.5, "b1": 0.25, "w2": 0.125, "b2": 0.25},
    }
    # w1 effective [1.0, -2.0]; w2 effective [0.375, -0.125]; b2 [0.0, 0.25]
    payload = struct.pack("7b", 2, -4, 0, 3, -1, 0, 1)
    raw = tiny_model.MAGIC + tiny_model._canonical(header) + b"\n" + payload
    path.write_bytes(raw)
    return path


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = _synthetic(Path(self.tmp.name) / "model.atltiny")
        self.model = tiny_model.load(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reencode_is_exact(self):
        self.assertEqual(tiny_model.reencode(self.model), self.path.read_bytes())

    def test_hash_is_over_the_whole_file(self):
        self.assertEqual(self.model["sha256"],
                         hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_predict_matches_hand_computation(self):
        # x = [1, -1] -> hidden = 1*1 + (-1)*(-2) = 3.0
        # logits = [3*0.375, 3*(-0.125) + 0.25] = [1.125, -0.125]
        live = tiny_model.predict(self.model, [1, 0])
        self.assertEqual(live["logits"], [1.125, -0.125])
        self.assertEqual(live["label"], 0)
        # x = [-1, 1] -> hidden = -3.0 -> relu 0 -> logits = b2
        dead = tiny_model.predict(self.model, [0, 1])
        self.assertEqual(dead["logits"], [0.0, 0.25])
        self.assertEqual(dead["label"], 1)

    def test_wrong_input_width_is_rejected(self):
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.predict(self.model, [1])

    def test_bad_magic_is_rejected(self):
        self.path.write_bytes(b"NOPE" + self.path.read_bytes()[4:])
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.load(self.path)

    def test_truncated_payload_is_rejected(self):
        raw = self.path.read_bytes()
        self.path.write_bytes(raw[:-1])
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.load(self.path)

    def test_trailing_bytes_are_rejected(self):
        self.path.write_bytes(self.path.read_bytes() + b"\x00")
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.load(self.path)

    def test_wrong_schema_is_rejected(self):
        header = dict(self.model["header"])
        header["schema"] = "atlas.tiny-model/2"
        payload = self.path.read_bytes().split(b"\n", 2)[2]
        self.path.write_bytes(tiny_model.MAGIC + tiny_model._canonical(header) +
                              b"\n" + payload)
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.load(self.path)

    def test_missing_tensor_is_rejected(self):
        header = json.loads(json.dumps(self.model["header"]))
        del header["shapes"]["b2"]
        payload = self.path.read_bytes().split(b"\n", 2)[2]
        self.path.write_bytes(tiny_model.MAGIC + tiny_model._canonical(header) +
                              b"\n" + payload)
        with self.assertRaises(tiny_model.TinyModelError):
            tiny_model.load(self.path)

    def test_bit_flip_changes_the_hash(self):
        raw = bytearray(self.path.read_bytes())
        raw[-1] ^= 0xFF
        self.path.write_bytes(bytes(raw))
        tampered = tiny_model.load(self.path)
        self.assertNotEqual(tampered["sha256"], self.model["sha256"])

    def test_xor_label_helper(self):
        bits = [0] * 32
        self.assertEqual(tiny_model.xor_label(bits), 0)
        bits[8] = 1
        self.assertEqual(tiny_model.xor_label(bits), 1)
        bits[16] = 1
        self.assertEqual(tiny_model.xor_label(bits), 0)


@unittest.skipUnless(ARTIFACT.is_file(), "trained tiny artifact is not present")
class TrainedArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = tiny_model.load(ARTIFACT)

    def test_round_trip_is_exact(self):
        self.assertEqual(tiny_model.reencode(self.model), ARTIFACT.read_bytes())

    def test_shape_and_size(self):
        header = self.model["header"]
        self.assertEqual(header["schema"], tiny_model.SCHEMA)
        self.assertEqual(header["dtype"], "int8")
        self.assertEqual(header["input"], 32)
        count = 1
        for name in tiny_model.ORDER:
            for dimension in header["shapes"][name]:
                count *= int(dimension)
        self.assertLess(len(ARTIFACT.read_bytes()), 4096)
        self.assertGreater(count, 2000)

    def test_learned_function_beats_chance(self):
        """The inscribed weights must actually compute the trained task."""
        import random

        rng = random.Random(7)
        hits = 0
        trials = 500
        for _ in range(trials):
            bits = [rng.getrandbits(1) for _ in range(32)]
            if tiny_model.predict(self.model, bits)["label"] == \
                    tiny_model.xor_label(bits):
                hits += 1
        accuracy = hits / trials
        self.assertGreater(accuracy, 0.8, f"accuracy {accuracy:.3f} is near chance")

    def test_header_reports_honest_metrics(self):
        metrics = self.model["header"]["metrics"]
        self.assertIn("test_accuracy", metrics)
        self.assertIn("quantized_test_accuracy", metrics)
        self.assertLess(metrics["test_accuracy"], 1.0)
        self.assertIn("task", self.model["header"])


if __name__ == "__main__":
    unittest.main()
