"""User skills live beside user data and shadow shipped ones by id."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import skills  # noqa: E402

SKILL = """---
name: {name}
description: {desc}
tags: [demo]
tools: []
---

Body.
"""


class UserSkills(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.builtin = root / "shipped" / "skills"
        self.user = root / "home" / "skills"
        self.builtin.mkdir(parents=True)
        self.user.mkdir(parents=True)
        self.patch = patch.multiple(
            skills,
            SKILLS_DIR=self.builtin,
            USER_SKILLS_DIR=self.user,
            CONFIG_FILE=root / "home" / "skills.json",
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def make(self, base: Path, skill_id: str, name: str, desc: str) -> None:
        folder = base / skill_id
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(SKILL.format(name=name, desc=desc))

    def test_both_directories_are_listed(self):
        self.make(self.builtin, "study", "Study", "shipped")
        self.make(self.user, "learned-abc", "Learned", "user")
        ids = {row["id"] for row in skills.list_skills()}
        self.assertEqual(ids, {"study", "learned-abc"})

    def test_user_skill_shadows_shipped(self):
        self.make(self.builtin, "study", "Study", "shipped")
        self.make(self.user, "study", "Study", "mine")
        rows = [r for r in skills.list_skills() if r["id"] == "study"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "mine")
        self.assertEqual(skills.load_skill("study")["description"], "mine")

    def test_unknown_and_unsafe_ids_are_rejected(self):
        self.assertIsNone(skills.load_skill("missing"))
        self.assertIsNone(skills.load_skill("../escape"))


if __name__ == "__main__":
    unittest.main()
