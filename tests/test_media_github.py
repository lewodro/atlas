"""Local image tools and the read-only GitHub tools."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fstools  # noqa: E402
import githubtools  # noqa: E402
import imagetools  # noqa: E402


class Images(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.patch = patch.multiple(
            fstools, workspace=lambda: self.root,
            CONFIG_FILE=self.root / "tools.json",
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def test_generate_writes_real_svg(self):
        result = imagetools.generate({"prompt": "a quiet mountain", "path": "images/m.svg"})
        self.assertTrue(result["ok"])
        text = (self.root / "images" / "m.svg").read_text()
        self.assertIn("<svg", text)
        self.assertIn("quiet mountain", text)
        self.assertEqual(result["artifact_hint"]["kind"], "image")

    def test_edit_changes_caption_and_refuses_non_svg(self):
        imagetools.generate({"prompt": "x", "path": "images/e.svg"})
        result = imagetools.edit({"path": "images/e.svg", "caption": "UPDATED"})
        self.assertIn("UPDATED", (self.root / "images" / "e.svg").read_text())
        (self.root / "note.txt").write_text("Read note.txt (1 chars):\nhi")
        with self.assertRaises(fstools.ToolError):
            imagetools.edit({"path": "note.txt"})


class GitHub(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "github.json"
        self.file.write_text(json.dumps({"repos": ["lewodro/atlas"]}))
        self.patch = patch.object(githubtools, "FILE", self.file)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def test_repo_must_be_allowlisted(self):
        self.assertEqual(githubtools.allowed_repos(), ["lewodro/atlas"])
        with self.assertRaises(fstools.ToolError):
            githubtools._repo("someone/else")

    def test_issues_are_formatted(self):
        payload = [{"number": 3, "state": "open", "title": "Bug",
                    "html_url": "https://github.com/lewodro/atlas/issues/3"}]
        done = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
        with patch.object(githubtools.shutil, "which", return_value="/usr/bin/gh"), \
             patch.object(githubtools.subprocess, "run", return_value=done):
            text = githubtools.issues({"repo": "lewodro/atlas"})
        self.assertIn("#3 [open] Bug", text)
        self.assertIn("https://github.com/lewodro/atlas/issues/3", text)


if __name__ == "__main__":
    unittest.main()
