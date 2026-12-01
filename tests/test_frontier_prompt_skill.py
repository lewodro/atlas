"""Frontier handoffs load the prompt craft skill before asking the local model."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402
import codebridge  # noqa: E402
import skills  # noqa: E402


class FrontierPromptSkill(unittest.TestCase):
    def test_selection_and_brief(self):
        self.assertEqual(skills.select_skill("prompt a frontier model for code"), "frontier-prompt")
        seen = []

        def answer(messages, *args, **kwargs):
            seen.append(messages[0]["content"])
            return type("Reply", (), {"content": '{"goal":"build a CLI"}'})()

        with patch.object(bridge.llm, "chat", side_effect=answer):
            self.assertEqual(bridge._brief("build a CLI", None)["goal"], "build a CLI")
        with patch.object(codebridge.llm, "chat", side_effect=answer):
            self.assertEqual(codebridge._spec("build a CLI", None)["goal"], "build a CLI")
        self.assertEqual(len(seen), 2)
        self.assertTrue(all("checkable success condition" in system for system in seen))


if __name__ == "__main__":
    unittest.main()
