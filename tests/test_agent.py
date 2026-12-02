"""Tests for the agent runtime: registry, permissions, skills, Git, artifacts."""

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

import artifacts  # noqa: E402
import context  # noqa: E402
import fstools  # noqa: E402
import gittools  # noqa: E402
import profiles  # noqa: E402
import registry  # noqa: E402
import skills  # noqa: E402
import workspace  # noqa: E402


class Registry(unittest.TestCase):
    def test_metadata_contract(self):
        required = {"id", "description", "schema", "availability", "category", "permission", "provider"}
        for row in registry.metadata():
            self.assertTrue(required <= set(row), row)
            self.assertIn(row["permission"], {"ALLOW", "ASK", "DENY"})

    def test_builtin_ids(self):
        ids = {row["id"] for row in registry.metadata()}
        self.assertTrue({
            "web_search", "web_fetch", "files",
            "git", "github",
        } <= ids)
        self.assertFalse({"git_status", "git_diff", "git_log"} & ids)

    def test_grouped_git_actions_keep_init_approval(self):
        self.assertEqual(registry.permission("git", {"action": "status"}), "ALLOW")
        self.assertEqual(registry.permission("git", {"action": "init"}), "ASK")
        self.assertEqual(registry.run("git", {"action": "init"})["error"], registry.NEEDS_APPROVAL)

    def test_memory_tool_requires_approval_to_write(self):
        self.assertEqual(registry.permission("memory", {"action": "search"}), "ALLOW")
        self.assertEqual(registry.permission("memory", {"action": "remember"}), "ASK")
        with patch.object(registry.memory, "recall", return_value="saved workspace note"):
            self.assertEqual(registry.run("memory", {"action": "search", "query": "note"})["data"],
                             "saved workspace note")

    def test_provider_registration(self):
        spec = registry.ToolSpec(
            id="future_provider_tool", description="A future provider tool.",
            parameters={"type": "object", "properties": {}},
            handler=lambda args: "registered", provider="future",
        )
        with patch.object(registry, "_SPECS", {}):
            registry.register(spec)
            self.assertTrue(any(d["function"]["name"] == spec.id for d in registry.definitions()))
            result = registry.run(spec.id, {})
            self.assertEqual(result["data"], "registered")
            self.assertEqual(result["provider"], "future")

    def test_structured_error(self):
        result = registry.run("does_not_exist", {})
        self.assertFalse(result["ok"])
        self.assertIn("unknown tool", result["error"])

    def test_skills_tools(self):
        listed = registry.run("skills_list", {})
        self.assertTrue(listed["ok"])
        self.assertIn("web-research", listed["data"])
        loaded = registry.run("skills_load", {"id": "web-research"})
        self.assertTrue(loaded["ok"])
        self.assertIn("web_fetch", loaded["data"])

    def test_ask_and_deny(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(registry, "PERMISSIONS_FILE", root / "permissions.json"), \
                 patch.object(registry, "ACTIVITY_FILE", root / "activity.jsonl"), \
                 patch.object(fstools, "status", return_value={"available": True, "workspace": str(root)}):
                # Writes stay inside the confined workspace; only destructive
                # actions require an explicit Allow.
                result = registry.run("files", {"action": "delete", "path": "x"})
                self.assertEqual(result["error"], registry.NEEDS_APPROVAL)
                self.assertFalse(result["ok"])
                registry.set_permission("web_fetch", "DENY")
                denied = registry.run("web_fetch", {"url": "https://example.org/"})
                self.assertFalse(denied["ok"])
                self.assertIn("denied", denied["error"])
                self.assertTrue((root / "activity.jsonl").exists())

    def test_workspace_permission_modes_are_isolated(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(registry, "PERMISSIONS_FILE", Path(folder) / "permissions.json"), \
                 patch.object(registry.profiles, "active", return_value="user"), \
                 patch.object(registry.workspaces, "is_primary", return_value=False), \
                 patch.object(registry.workspaces, "active", return_value={"id": "alpha"}) as active:
                registry.set_mode("trusted")
                self.assertEqual(registry.permission("git", {"action": "init"}), "ALLOW")
                registry.set_permission("web_fetch", "DENY")
                self.assertEqual(registry.permission("web_fetch"), "DENY")
                active.return_value = {"id": "beta"}
                self.assertEqual(registry.mode(), "balanced")
                self.assertEqual(registry.permission("git", {"action": "init"}), "ASK")
                self.assertEqual(registry.permission("web_fetch"), "ALLOW")


class Skills(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        skill = self.dir / "demo-skill"
        skill.mkdir()
        (skill / "SKILL.md").write_text(
            "---\nname: Demo skill\ndescription: Explore repositories and files\n"
            "tags: [repo, files]\ntools: [filesystem]\n---\n\n# Demo\nFull instructions here.\n"
        )
        self.patches = [
            patch.object(skills, "SKILLS_DIR", self.dir),
            patch.object(skills, "CONFIG_FILE", self.dir / "skills.json"),
        ]
        for item in self.patches: item.start()

    def tearDown(self):
        for item in reversed(self.patches): item.stop()
        self.tmp.cleanup()

    def test_lazy_loading(self):
        listed = skills.list_skills()[0]
        self.assertNotIn("body", listed)
        loaded = skills.load_skill("demo-skill")
        self.assertIn("Full instructions", loaded["body"])

    def test_selection(self):
        self.assertEqual(skills.select_skill("explore the repository files"), "demo-skill")
        self.assertIsNone(skills.select_skill("weather today"))

    def test_disable(self):
        skills.set_enabled("demo-skill", False)
        self.assertFalse(skills.list_skills()[0]["enabled"])
        self.assertIsNone(skills.select_skill("explore the repository files"))


class GitAndWorkspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@local"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.repo, check=True)
        (self.repo / "a.txt").write_text("one\n")
        subprocess.run(["git", "add", "a.txt"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "first"], cwd=self.repo, check=True)
        (self.repo / "a.txt").write_text("two\n")
        self.patch = patch.object(fstools, "CONFIG_FILE", Path(self.tmp.name) / "tools.json")
        self.patch.start()
        fstools.configure_workspace(str(self.repo))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_status_diff_log(self):
        self.assertTrue(gittools.is_repo())
        info = gittools.status_info()
        self.assertTrue(info["dirty"])
        self.assertEqual(info["changed"], 1)
        self.assertIn("a.txt", gittools.diff_text())
        self.assertIn("first", gittools.log_text())

    def test_workspace_context(self):
        ctx = workspace.context()
        self.assertTrue(ctx["configured"])
        self.assertTrue(ctx["is_git"])
        self.assertTrue(ctx["dirty"])
        self.assertIn("repo", workspace.line())


class Artifacts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(artifacts, "DB", Path(self.tmp.name) / "artifacts.db")
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_register_and_preview(self):
        item = artifacts.register("notes.md", "markdown", content="# Hello")
        self.assertEqual(item["preview"], "# Hello")
        self.assertEqual(artifacts.get(item["id"])["title"], "notes.md")
        self.assertEqual(len(artifacts.list_all()), 1)
        with patch.object(profiles, "active", return_value="other"):
            self.assertEqual(artifacts.list_all(), [])
            self.assertIsNone(artifacts.get(item["id"]))
        self.assertTrue(artifacts.delete(item["id"]))
        self.assertIsNone(artifacts.get(item["id"]))


if __name__ == "__main__":
    unittest.main()


class ContextPack(unittest.TestCase):
    def test_card_uses_only_runtime_state(self):
        facts = [
            {"content": "The user keeps notes in Markdown.", "category": "preferences"},
            {"content": "The user studies computing science.", "category": "education"},
        ]
        info = {
            "configured": True, "root": "/tmp/project", "repo": "project",
            "branch": "main", "dirty": False, "changed": 0, "is_git": True,
        }
        with patch.object(profiles, "search", return_value=facts), \
             patch.object(workspace, "context", return_value=info), \
             patch.object(skills, "list_skills", return_value=[
                 {"id": "web-research", "description": "Research", "tools": ["web_search"], "enabled": True}
             ]), \
             patch.object(fstools, "list_dir", side_effect=fstools.ToolError("skip")), \
             patch.object(fstools, "read", side_effect=fstools.ToolError("skip")):
            card = context.card("what do I keep notes in")
        self.assertIn("SAVED FACTS", card)
        self.assertIn("Markdown", card)
        self.assertIn("WORKSPACE: /tmp/project", card)
        self.assertIn("SKILLS INSTALLED: web-research", card)
        self.assertNotIn("Vasilii", card)

    def test_public_repo_has_no_local_profile_data(self):
        forbidden = ("Vasilii", "Orlov", "miro@local", "192.168.1.42")
        root = Path(__file__).resolve().parent.parent
        for folder in ("*.py", "web/*", "skills/*/*", "docs/*.md", "README.md"):
            for path in root.glob(folder):
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for word in forbidden:
                    self.assertNotIn(word, text, f"{word} found in {path.name}")
