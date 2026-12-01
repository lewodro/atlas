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
import memory  # noqa: E402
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

    def test_sessions_and_notes_do_not_cross_workspaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            with patch.object(workspaces, "FILE", root / "workspaces.json"), \
                 patch.object(workspaces, "LEGACY_TOOLS", root / "missing.json"), \
                 patch.object(memory, "DB_PATH", root / "atlas.db"), \
                 patch.object(memory, "NOTES", root / "notes"):
                a = workspaces.open_folder(str(root / "a"))
                memory._migrate()
                session = memory.create_session(title="A only")
                memory.log_turn("user", "private A", session_id=session)
                a_notes = memory.notes_root()
                workspaces.open_folder(str(root / "b"))
                self.assertFalse(memory.session_exists(session))
                self.assertEqual(memory.session_messages(session), [])
                self.assertEqual(memory.list_sessions(), [])
                self.assertNotEqual(a_notes, memory.notes_root())
                workspaces.switch(a["id"])
                self.assertTrue(memory.session_exists(session))
                self.assertEqual(memory.session_messages(session)[0]["content"], "private A")


if __name__ == "__main__":
    unittest.main()
