"""Completed model weights become discoverable without a second download."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hfdownloads
import modelinventory


class DownloadInventoryTest(unittest.TestCase):
    def test_completed_weights_register_their_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'weights'
            folder.mkdir()
            file = folder / 'model.safetensors'
            file.write_bytes(b'weights')
            job = {'repo':'example/model', 'repo_type':'model', 'file':'model.safetensors',
                   'destination':str(folder), 'total':7, 'completed':0,
                   'status':'downloading', 'cancel':False, 'error':''}
            with patch.object(modelinventory, 'PATHS_FILE', root/'paths.json'), \
                 patch.object(hfdownloads, 'hf_hub_download', return_value=str(file)):
                hfdownloads._worker(job)
                self.assertEqual(job['status'], 'completed')
                self.assertIn(str(folder.resolve()), modelinventory.paths())
