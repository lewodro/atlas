"""Capacity-aware prompt compiler."""

from __future__ import annotations

import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import prompt  # noqa: E402


class Compiler(unittest.TestCase):
    def test_small_model_keeps_goal_and_rules(self):
        text = prompt.compile(
            "create a file and verify it",
            memory="M" * 4000, activity="A" * 4000, model="qwen2.5:3b",
        )
        self.assertIn("USER GOAL", text)
        self.assertIn("DONE WHEN", text)
        self.assertIn("TOOL / LOOP", text)
        self.assertNotIn("M" * 100, text)
        self.assertLessEqual(len(text), prompt.CAPACITY["small"] + 200)

    def test_large_model_keeps_context(self):
        text = prompt.compile("explain this", memory="REMEMBER_ME",
                              activity="ACTIVE_NOW", tier="frontier")
        self.assertIn("REMEMBER_ME", text)
        self.assertIn("ACTIVE_NOW", text)

    def test_done_condition_is_observable(self):
        self.assertIn("verification", prompt.done_condition("run the test and verify").lower())
        self.assertIn("file exists", prompt.done_condition("write a note").lower())
