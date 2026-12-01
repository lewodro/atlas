"""Human explorer operations are separate from agent workspace confinement."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import humanfiles


class HumanFiles(unittest.TestCase):
    def test_browse_edit_search_and_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = root / "project"
            humanfiles.create(str(folder), directory=True)
            path = folder / "note.txt"
            humanfiles.create(str(path))
            listing = humanfiles.list_dir(str(folder))
            self.assertEqual(listing["items"][0]["name"], "note.txt")
            loaded = humanfiles.read(str(path))
            saved = humanfiles.save(str(path), "hello", modified=loaded["modified"])
            self.assertEqual(saved["content"], "hello")
            with self.assertRaises(ValueError):
                humanfiles.save(str(path), "stale", modified=loaded["modified"])
            self.assertIn(str(path), humanfiles.search(str(root), "note")["matches"])
            moved = humanfiles.move(str(path), str(folder / "renamed.txt"))
            with self.assertRaises(ValueError):
                humanfiles.delete(moved["path"], "wrong")
            humanfiles.delete(moved["path"], "renamed.txt")
            self.assertFalse((folder / "renamed.txt").exists())

    def test_hidden_and_symlink_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "target.txt"
            target.write_text("keep")
            link = root / "link.txt"
            link.symlink_to(target)
            (root / ".hidden").write_text("secret")
            self.assertNotIn(".hidden", [row["name"] for row in humanfiles.list_dir(str(root))["items"]])
            self.assertIn(".hidden", [row["name"] for row in humanfiles.list_dir(str(root), hidden=True)["items"]])
            humanfiles.delete(str(link), "link.txt")
            self.assertEqual(target.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
