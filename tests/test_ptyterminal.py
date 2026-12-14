"""Native shell PTYs accept interactive commands and workspace isolation."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ptyterminal  # noqa: E402


@unittest.skipUnless(ptyterminal.SUPPORTED, "interactive PTY needs a POSIX system")
class TerminalPTY(unittest.TestCase):
    def test_shell_streams_external_cli_and_ctrl_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.object(ptyterminal.workspaces, "active", return_value={
                "id": "test-workspace", "path": str(root),
            }), patch.object(ptyterminal.profiles, "active", return_value="tester"):
                session = ptyterminal.create(cols=80, rows=24)
                try:
                    ptyterminal.write(session["id"], "node --version; tty; printf 'ATLAS_DONE\\n'\n")
                    output = ""
                    cursor = 0
                    for _ in range(50):
                        response = ptyterminal.read(session["id"], cursor)
                        output += response["output"]
                        cursor = response["cursor"]
                        if "ATLAS_DONE" in output and "/dev/tty" in output:
                            break
                        time.sleep(0.1)
                    self.assertIn("ATLAS_DONE", output)
                    self.assertIn("/dev/tty", output)
                    ptyterminal.write(session["id"], "sleep 10\n")
                    time.sleep(0.2)
                    ptyterminal.write(session["id"], "\x03")
                    ptyterminal.write(session["id"], "printf 'INTERRUPTED\\n'\n")
                    for _ in range(30):
                        response = ptyterminal.read(session["id"], cursor)
                        output += response["output"]
                        cursor = response["cursor"]
                        if "INTERRUPTED" in output:
                            break
                        time.sleep(0.1)
                    self.assertIn("INTERRUPTED", output)
                    with patch.object(ptyterminal.workspaces, "active", return_value={
                        "id": "other", "path": str(root),
                    }):
                        with self.assertRaises(ValueError):
                            ptyterminal.read(session["id"])
                finally:
                    ptyterminal.close(session["id"])


if __name__ == "__main__":
    unittest.main()
