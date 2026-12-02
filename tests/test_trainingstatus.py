"""Training dashboard reads only the active workspace artifacts."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import trainingstatus


class TrainingStatusTest(unittest.TestCase):
    def test_reads_results_and_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'configs').mkdir()
            (root/'evaluations').mkdir()
            (root/'adapters/smoke').mkdir(parents=True)
            (root/'configs/smoke.json').write_text(json.dumps({
                'model':'local', 'data':'datasets/processed', 'iters':1,
                'adapter_path':'adapters/smoke'}))
            (root/'evaluations/baseline.txt').write_text('Test loss 3.546, Test ppl 34.671.')
            (root/'adapters/smoke/adapters.safetensors').write_bytes(b'data')
            with patch.object(trainingstatus.workspaces, 'active', return_value={
                'path':str(root), 'name':'training'}):
                result = trainingstatus.status()
            self.assertTrue(result['available'])
            self.assertEqual(result['results']['baseline']['loss'], 3.546)
            self.assertEqual(result['adapter']['bytes'], 4)
