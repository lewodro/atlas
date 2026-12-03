"""Local inventory distinguishes inference artifacts from trainable weights."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modelinventory


class ModelInventoryTest(unittest.TestCase):
    def test_directory_formats_and_training_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "qwen.gguf").write_bytes(b"GGUF")
            model = root / "mlx-model"
            model.mkdir()
            (model / "config.json").write_text(json.dumps({"model_type": "qwen2", "max_position_embeddings": 32768}))
            (model / "model.safetensors").write_bytes(b"weights")
            (model / "model-00002-of-00002.safetensors").write_bytes(b"more")
            with patch.object(modelinventory, "_directory_roots", return_value=[root]):
                items = modelinventory._local_models()
            by_format = {item["format"]: item for item in items}
            self.assertFalse(by_format["gguf"]["trainable"])
            self.assertTrue(by_format["safetensors"]["trainable"])
            self.assertEqual(by_format["safetensors"]["context_length"], 32768)
            self.assertEqual(by_format["safetensors"]["files"], 2)
            self.assertEqual(by_format["safetensors"]["size"], 11)
            self.assertEqual(len(items), 2)
