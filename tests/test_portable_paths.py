"""Installed packages keep user data outside the install directory."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import fstools  # noqa: E402
import workspaces  # noqa: E402


class DataRoots(unittest.TestCase):
    def test_checkout_keeps_repo_local_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home = Path(tmp) / "repo", Path(tmp) / "home"
            self.assertEqual(
                config.resolve_dir(None, root, home, True, "data"), root / "data")
            self.assertEqual(
                config.resolve_dir(None, root, home, True, "notes"), root / "notes")

    def test_installed_uses_home_not_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home = Path(tmp) / "site-packages", Path(tmp) / "home"
            self.assertEqual(
                config.resolve_dir(None, root, home, False, "data"), home / "data")
            self.assertEqual(
                config.resolve_dir("", root, home, False, "notes"), home / "notes")

    def test_explicit_setting_wins_everywhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom"
            self.assertEqual(
                config.resolve_dir(str(custom), Path(tmp), Path(tmp), True, "data"),
                custom)

    def test_home_defaults_to_dot_atlas(self):
        self.assertEqual(config.home_dir(""), Path("~/.atlas").expanduser())
        self.assertEqual(config.home_dir("/srv/atlas"), Path("/srv/atlas"))


class Workspace(unittest.TestCase):
    def test_default_workspace_exists(self):
        self.assertTrue(config.DEFAULT_WORKSPACE.is_dir())

    def test_explicit_workspace_is_used_and_confined(self):
        with tempfile.TemporaryDirectory() as tmp:
            active = {"id": "w-test", "name": "t", "path": tmp}
            with patch.object(workspaces, "active", return_value=active):
                self.assertEqual(fstools.workspace(), Path(tmp).resolve())
                with self.assertRaises(fstools.ToolError):
                    fstools.read("../outside.txt")

    def test_missing_workspace_is_an_error(self):
        active = {"id": "w-gone", "name": "g", "path": "/nonexistent/atlas"}
        with patch.object(workspaces, "active", return_value=active):
            with self.assertRaises(fstools.ToolError):
                fstools.workspace()


if __name__ == "__main__":
    unittest.main()
