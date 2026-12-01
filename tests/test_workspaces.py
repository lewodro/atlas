"""Workspace catalog migration, switching and instruction isolation."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fstools  # noqa: E402
import workspaces  # noqa: E402


class Workspaces(unittest.TestCase):
    def test_open_switch_create_and_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first"
            first.mkdir()
            (first / "AGENTS.md").write_text("FIRST PROJECT ONLY")
            second = root / "second"
            second.mkdir()
            legacy = root / "tools.json"
            legacy.write_text(json.dumps({"workspace": str(first)}))
            with patch.object(workspaces, "FILE", root / "workspaces.json"), \
                 patch.object(workspaces, "LEGACY_TOOLS", legacy):
                self.assertEqual(workspaces.active()["path"], str(first.resolve()))
                self.assertIn("FIRST PROJECT ONLY", workspaces.instructions())
                opened = workspaces.open_folder(str(second))
                self.assertEqual(workspaces.active()["id"], opened["id"])
                self.assertEqual(workspaces.instructions(), "")
                workspaces.switch(workspaces.list_workspaces()[0]["id"])
                self.assertIn("FIRST PROJECT ONLY", workspaces.instructions())
                created = workspaces.create(str(root / "new"))
                self.assertTrue(Path(created["path"]).is_dir())
                workspaces.close(created["id"])
                self.assertEqual(len(workspaces.list_workspaces()), 2)

    def test_agent_files_follow_selected_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            with patch.object(workspaces, "FILE", root / "workspaces.json"), \
                 patch.object(workspaces, "LEGACY_TOOLS", root / "missing.json"):
                workspaces.open_folder(str(root / "a"))
                self.assertEqual(fstools.workspace(), (root / "a").resolve())
                workspaces.open_folder(str(root / "b"))
                self.assertEqual(fstools.workspace(), (root / "b").resolve())


if __name__ == "__main__":
    unittest.main()
