"""Frontier egress policy."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import frontierpolicy as fp  # noqa: E402


class Policy(unittest.TestCase):
    def test_allow_and_redact(self):
        self.assertEqual(fp.check("summarize this function")["decision"], "allow")
        safe, verdict = fp.prepare("use key sk-abcdefghijklmnop to deploy")
        self.assertIsNotNone(safe)
        self.assertNotIn("sk-abcdefghijklmnop", safe)
        self.assertTrue(verdict["redacted"])

    def test_local_only_is_blocked(self):
        safe, verdict = fp.prepare("send my personal notes to the model")
        self.assertIsNone(safe)
        self.assertEqual(verdict["decision"], "block")

    def test_consent_is_opt_in(self):
        with patch.dict(os.environ, {"ATLAS_FRONTIER_CONSENT": "1",
                                     "ATLAS_FRONTIER_POLICY": "strict"}):
            self.assertEqual(fp.check("this is confidential")["decision"], "consent")
