"""Completed model weights become discoverable without a second download."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hfdownloads
import modelinventory


class DownloadInventoryTest(unittest.TestCase):
    def test_existing_weights_are_registered_without_downloading_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            weights = root / 'model.gguf'
            weights.write_bytes(b'GGUF')
            listing = {'files': [{'path': 'model.gguf', 'size': 4}]}
            with patch.object(modelinventory, 'PATHS_FILE', root/'paths.json'), \
                 patch.object(hfdownloads, 'listing', return_value=listing), \
                 patch.object(hfdownloads, 'hf_hub_download') as download:
                result = hfdownloads.start('example/model', 'model.gguf', str(root))
                self.assertTrue(result['duplicate'])
                self.assertIn(str(root.resolve()), modelinventory.paths())
                download.assert_not_called()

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
