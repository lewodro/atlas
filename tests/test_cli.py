"""The unified `atlas` entry point dispatches without importing scripts."""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli  # noqa: E402
from version import __version__  # noqa: E402


class Dispatch(unittest.TestCase):
    def route(self, *argv):
        calls = []

        def fake_run(path, run_name):
            calls.append((Path(path).name, list(sys.argv)))

        with patch.object(cli.runpy, "run_path", side_effect=fake_run):
            self.assertEqual(cli.main(list(argv)), 0)
        return calls[-1]

    def test_bare_atlas_opens_chat(self):
        self.assertEqual(self.route(), ("main.py", ["atlas"]))

    def test_question_is_one_shot(self):
        name, argv = self.route("what is a pointer?")
        self.assertEqual(name, "main.py")
        self.assertEqual(argv, ["atlas", "--once", "what is a pointer?"])

    def test_web_opens_browser_and_serve_does_not(self):
        self.assertEqual(self.route("web", "--port", "7900")[1],
                         ["atlas", "--open", "--port", "7900"])
        self.assertEqual(self.route("serve")[1], ["atlas"])

    def test_tool_groups_pass_their_subcommand(self):
        self.assertEqual(self.route("tools", "list")[1], ["atlas", "tools", "list"])
        self.assertEqual(self.route("memory", "search", "x")[1],
                         ["atlas", "memory", "search", "x"])

    def test_short_aliases_keep_their_flags(self):
        self.assertEqual(self.route("today")[1], ["atlas", "--scan"])
        self.assertEqual(self.route("use", "qwen2.5:3b")[1],
                         ["atlas", "--use", "qwen2.5:3b"])
        self.assertEqual(self.route("remember", "x")[1], ["atlas", "--remember", "x"])

    def test_flags_go_to_chat(self):
        self.assertEqual(self.route("--once", "hi")[1], ["atlas", "--once", "hi"])
        self.assertEqual(self.route("--frontier")[1], ["atlas", "--frontier"])

    def test_version_and_help(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            cli.main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertIn(__version__, out.getvalue())

        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["help"])


if __name__ == "__main__":
    unittest.main()
