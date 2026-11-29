"""Rule-based loop limits and completion."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import harnessrules as hr  # noqa: E402


class Rules(unittest.TestCase):
    def test_limits_scale_and_env_override(self):
        small = hr.for_model("qwen-local:latest")
        large = hr.for_model("deepseek-r1:70b")
        self.assertLessEqual(small.max_steps, large.max_steps)
        with patch.dict(os.environ, {"ATLAS_LOOP_STEPS": "5"}):
            self.assertEqual(hr.for_model().max_steps, 5)

    def test_satisfied_requires_evidence(self):
        goal = "create a file printing RULE_OK and run it"
        self.assertFalse(hr.satisfied(goal, [])[0])
        steps = [
            {"tool": "files", "ok": True, "verified": True,
             "text": "Wrote demo/x.py"},
            {"tool": "terminal", "ok": True, "verified": True,
             "text": "RULE_OK"},
        ]
        ok, note = hr.satisfied(goal, steps)
        self.assertTrue(ok, note)
        steps[1]["ok"] = False
        self.assertFalse(hr.satisfied(goal, steps)[0])
