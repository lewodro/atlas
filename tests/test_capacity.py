"""Capacity profiles."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import capacity  # noqa: E402


class Profiles(unittest.TestCase):
    def test_small_vs_large(self):
        small = capacity.profile("qwen-local:latest")
        large = capacity.profile("deepseek-r1:70b")
        self.assertLess(small["skill_slots"], large["skill_slots"])
        self.assertLess(len(small["tools"]), len(large["tools"]))
        self.assertTrue(large["forged_skills"])

    def test_frontier_unlocks_code_writer(self):
        self.assertTrue(capacity.profile(tier="frontier")["frontier_code"])
