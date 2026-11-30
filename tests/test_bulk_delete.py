"""Bulk chat deletion: the memory layer it relies on."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory


class BulkDelete(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "notes").mkdir()
        (root / "data").mkdir()
        self.globals = patch.multiple(
            memory,
            NOTES=root / "notes",
            DB_PATH=root / "data" / "atlas.db",
            EMBED_CACHE=root / "data" / "embeddings.json",
        )
        self.globals.start()
        memory._migrate()

    def tearDown(self) -> None:
        self.globals.stop()
        self.tmp.cleanup()

    def test_delete_removes_session_and_turns(self) -> None:
        first = memory.create_session(mode="agent")
        second = memory.create_session(mode="agent")
        memory.log_turn("user", "hello", "agent", first)
        memory.delete_session(first)

        self.assertFalse(memory.session_exists(first))
        self.assertTrue(memory.session_exists(second))
        self.assertEqual(memory.session_messages(first), [])

    def test_terminal_session_is_permanent(self) -> None:
        with self.assertRaises(ValueError):
            memory.delete_session(memory.CLI_SESSION)

    def test_missing_session_is_harmless(self) -> None:
        memory.delete_session("does-not-exist")
        self.assertFalse(memory.session_exists("does-not-exist"))


if __name__ == "__main__":
    unittest.main()
