"""One registry drives model tools, CLI, server API and the GUI.

A provider (built-in or future MCP/GitHub/etc.) registers a ToolSpec. Nothing
else hardcodes a tool list. Specs carry id, description, schema, availability,
category, permission level and provider.

Permission levels:
  ALLOW  run automatically
  ASK    needs explicit approval for that call
  DENY   never advertised, never run
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import config
import profiles
import workspaces
import fstools
import githubtools
import gittools
import imagetools
import mathtools
import memory
import research
import skills
import termtools
import webtools

PERMISSIONS_FILE = config.ROOT_DATA / "permissions.json"
ACTIVITY_FILE = config.ROOT_DATA / "tool_activity.jsonl"
LOCK = threading.Lock()

LEVELS = {"ALLOW", "ASK", "DENY"}
LEGACY_GROUP_ACTIONS = {"git_init", "git_status", "git_diff", "git_log",
                        "github_issues", "github_prs", "github_repo"}


@dataclass
class ToolSpec:
    id: str
    description: str
    parameters: dict
    handler: Callable[[dict], Any]
    category: str = "general"
    permission: str | Callable[[dict], str] = "ALLOW"
    provider: str = "atlas"
    available: Callable[[], bool] | bool = True
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def definition(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.id,
                "description": self.description[:260],
                "parameters": self.parameters,
            },
        }

    def metadata(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "schema": self.parameters,
            "category": self.category,
            "permission": (self.permission if isinstance(self.permission, str) else "ASK"),
            "provider": self.provider,
            "availability": bool(self.available() if callable(self.available) else self.available),
            "available": bool(self.available() if callable(self.available) else self.available),
            "aliases": list(self.aliases),
        }


_SPECS: dict[str, ToolSpec] = {}
_CUSTOM_LOADED = False


def _ensure_custom() -> None:
    """Load gitignored user tools once, through this same registry."""
    global _CUSTOM_LOADED
    if _CUSTOM_LOADED:
        return
    _CUSTOM_LOADED = True
    try:
        import customtools
        customtools.register_all()
    except Exception:
        pass
    try:
        import sharetools
        sharetools.register()
    except Exception:
        pass
    try:
        import mcpbridge
        mcpbridge.register_all()
    except Exception:
        pass


def register(spec: ToolSpec) -> ToolSpec:
    _SPECS[spec.id] = spec
    return spec


def specs() -> dict[str, ToolSpec]:
    _ensure_custom()
    return dict(_SPECS)


def get(tool_id: str) -> ToolSpec | None:
    return _SPECS.get(tool_id)


def _permissions() -> dict:
    if PERMISSIONS_FILE.exists():
        try:
            value = json.loads(PERMISSIONS_FILE.read_text())
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _scope_key() -> str:
    return f"{profiles.active()}:{workspaces.active()['id']}"


def _scope(data: dict) -> dict:
    return data.get("scopes", {}).get(_scope_key(), {})


def mode() -> str:
    return _scope(_permissions()).get("mode", "balanced")


def set_mode(value: str) -> str:
    if value not in {"approval", "balanced", "trusted"}:
        raise ValueError("unknown permission mode")
    data = _permissions()
    data.setdefault("scopes", {}).setdefault(_scope_key(), {})["mode"] = value
    PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PERMISSIONS_FILE.write_text(json.dumps(data, indent=2) + "\n")
    return value


def permission(tool_id: str, args: dict | None = None) -> str:
    _ensure_custom()
    data = _permissions()
    override = _scope(data).get("tools", {}).get(tool_id)
    if override not in LEVELS and workspaces.is_primary():
        override = data.get(tool_id)  # migrate old machine-wide choices only in the original workspace
    if override in LEVELS:
        return override
    spec = _SPECS.get(tool_id)
    if not spec:
        return "DENY"
    policy_mode = mode()
    if policy_mode == "approval":
        return "ASK"
    if policy_mode == "trusted":
        return "ALLOW"
    level = spec.permission(args or {}) if callable(spec.permission) else spec.permission
    return level if level in LEVELS else "DENY"


def set_permission(tool_id: str, level: str) -> str:
    if level not in LEVELS:
        raise ValueError(f"permission must be one of {sorted(LEVELS)}")
    if tool_id not in _SPECS:
        raise ValueError(f"unknown tool {tool_id}")
    data = _permissions()
    data.setdefault("scopes", {}).setdefault(_scope_key(), {}).setdefault("tools", {})[tool_id] = level
    PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PERMISSIONS_FILE.write_text(json.dumps(data, indent=2) + "\n")
    return level


def is_available(spec: ToolSpec) -> bool:
    return bool(spec.available() if callable(spec.available) else spec.available)


def definitions() -> list[dict]:
    """Small, current tool list for the local model."""
    _ensure_custom()
    return [
        spec.definition()
        for spec in _SPECS.values()
        if spec.id not in LEGACY_GROUP_ACTIONS and is_available(spec) and permission(spec.id) != "DENY"
    ]


def metadata() -> list[dict]:
    _ensure_custom()
    return [spec.metadata() for spec in _SPECS.values() if spec.id not in LEGACY_GROUP_ACTIONS]


NEEDS_APPROVAL = "NEEDS_APPROVAL"


def run(tool_id: str, args: dict | None = None, *, approved: bool = False) -> dict:
    """Execute a tool and record real activity. Always returns a structured result."""
    _ensure_custom()
    args = args or {}
    started = time.perf_counter()
    result: dict[str, Any] = {
        "tool": tool_id,
        "provider": _SPECS[tool_id].provider if tool_id in _SPECS else "unknown",
        "ok": False,
        "data": "",
        "error": None,
        "duration_ms": 0,
        "permission": permission(tool_id, args),
    }

    try:
        spec = _SPECS.get(tool_id)
        if spec is None:
            result["error"] = f"unknown tool {tool_id}"
        elif not is_available(spec):
            result["error"] = f"{tool_id} is not available"
        elif result["permission"] == "DENY":
            result["error"] = f"{tool_id} is denied by permission policy"
        elif result["permission"] == "ASK" and not approved:
            result["error"] = NEEDS_APPROVAL
        else:
            value = spec.handler(args)
            if isinstance(value, dict):
                result.update(value)
                result["ok"] = bool(value.get("ok", True))
                result["data"] = value.get("data", "")
                result["error"] = value.get("error")
            else:
                result["data"] = str(value)
                result["ok"] = True
    except Exception as exc:  # structured, never crash the agent loop
        result["error"] = f"{type(exc).__name__}: {exc}"

    result["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    _record(result)
    return result


def content(result: dict) -> str:
    """What the model sees as the tool message."""
    if result.get("error") == NEEDS_APPROVAL:
        return f"TOOL ERROR [{result['tool']}]: permission required, ask the user to approve."
    if not result.get("ok"):
        return f"TOOL ERROR [{result['tool']}]: {result.get('error') or 'failed'}"
    return str(result.get("data") or "")


def _record(result: dict) -> None:
    event = {
        "ts": int(time.time()),
        "tool": result["tool"],
        "provider": result.get("provider", "unknown"),
        "ok": bool(result.get("ok")),
        "error": result.get("error"),
        "duration_ms": result.get("duration_ms", 0),
    }
    try:
        ACTIVITY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOCK:
            with ACTIVITY_FILE.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event) + "\n")
            lines = ACTIVITY_FILE.read_text(encoding="utf-8").splitlines()
            if len(lines) > 2000:
                ACTIVITY_FILE.write_text("\n".join(lines[-1000:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def activity(limit: int = 500) -> list[dict]:
    if not ACTIVITY_FILE.exists():
        return []
    try:
        rows = [json.loads(line) for line in ACTIVITY_FILE.read_text(encoding="utf-8").splitlines()[-limit:]]
    except (json.JSONDecodeError, OSError):
        return []
    return rows


# ------------------------------------------------------------- built-ins

def _web_search(args: dict) -> str:
    return webtools.format_search(args.get("query", ""), int(args.get("limit", 5)))


def _web_fetch(args: dict) -> str:
    return webtools.fetch_page(args.get("url", ""))


def _company_research(args: dict) -> str:
    return research.company(
        args.get("company", ""),
        sources=args.get("sources"),
    )["digest"]


def _plot(args: dict) -> str:
    if args.get("eval_at") is not None:
        return mathtools.evaluate(args.get("expression", ""), float(args["eval_at"]))
    return mathtools.plot(
        args.get("expression", ""),
        float(args.get("xmin", -3.14)), float(args.get("xmax", 3.14)),
        int(args.get("width", 48)), int(args.get("height", 9)),
    )


def _file_manager(args: dict) -> Any:
    action = str(args.get("action", "")).lower()
    path_value = str(args.get("path") or "").strip()
    destination = str(args.get("destination") or "").strip()
    if action == "move":
        path = path_value or destination
    else:
        candidates = [path_value, destination]
        path = next((c for c in candidates if "/" in c or "." in Path(c).name), None) \
            or next((c for c in candidates if c), ".") or "."
    if action == "list":
        return fstools.list_dir(path)
    if action == "read":
        return fstools.read(path)
    if action == "write":
        text = fstools.write(path, args.get("content", ""))
        return {"ok": True, "data": text,
                "artifact_hint": {"title": path, "kind": "file", "path": path}}
    if action == "mkdir":
        return fstools.mkdir(path)
    if action == "move":
        return fstools.move(path, str(args.get("new_path") or destination))
    if action == "delete":
        return fstools.delete(path)
    raise ValueError("action must be list, read, write, mkdir, move or delete")


def _terminal(args: dict) -> str:
    return termtools.run(args.get("command", ""))


def _skills_list(args: dict) -> str:
    rows = skills.list_skills()
    return "\n".join(
        f"{s['id']}: {s['description']} [{', '.join(s['tools'])}]"
        for s in rows if s["enabled"]
    ) or "No skills installed."


def _skills_load(args: dict) -> str:
    skill_id = str(args.get("id", ""))
    item = skills.load_skill(skill_id)
    if not item:
        raise ValueError(f"no such skill: {skill_id}")
    return f"SKILL {item['name']}:\n{item['body'][:3000]}"


def _memory_group(args: dict) -> str:
    action = str(args.get("action", "search"))
    if action == "search":
        return memory.recall(str(args.get("query", "")), k=5) or "No matching workspace notes."
    if action == "remember":
        content = str(args.get("content", "")).strip()
        if not content:
            raise ValueError("content is required")
        return f"Saved workspace note: {memory.remember(content).name}"
    raise ValueError("action must be search or remember")


def _git_init(args: dict) -> str:
    return gittools.init_repo()


def _git_status(args: dict) -> str:
    return gittools.status_text()


def _git_diff(args: dict) -> str:
    return gittools.diff_text()


def _git_log(args: dict) -> str:
    return gittools.log_text(int(args.get("limit", 8)))


def _git_group(args: dict) -> str:
    action = str(args.get("action", "status"))
    handlers = {"init": _git_init, "status": _git_status, "diff": _git_diff,
                "log": _git_log}
    if action not in handlers:
        raise ValueError("action must be init, status, diff or log")
    return handlers[action](args)


def _image_generate(args: dict) -> dict:
    return imagetools.generate(args)


def _image_edit(args: dict) -> dict:
    return imagetools.edit(args)


def _github_issues(args: dict) -> str:
    return githubtools.issues(args)


def _github_pulls(args: dict) -> str:
    return githubtools.pulls(args)


def _github_repo(args: dict) -> str:
    return githubtools.repo_info(args)


def _github_group(args: dict) -> str:
    action = str(args.get("action", "repo"))
    handlers = {"repo": _github_repo, "issues": _github_issues, "prs": _github_pulls}
    if action not in handlers:
        raise ValueError("action must be repo, issues or prs")
    return handlers[action](args)


def register_builtins() -> None:
    register(ToolSpec(
        id="memory", description="Search or save notes for the active user and workspace.",
        parameters={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["search", "remember"]},
            "query": {"type": "string"}, "content": {"type": "string"}},
            "required": ["action"]}, handler=_memory_group, category="memory",
        permission=lambda args: "ASK" if args.get("action") == "remember" else "ALLOW",
    ))
    register(ToolSpec(
        id="git", description="Inspect the active workspace Git repository: status, diff, log or initialize it.",
        parameters={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["status", "diff", "log", "init"]},
            "limit": {"type": "integer", "description": "log entries, default 8"}},
            "required": ["action"]},
        handler=_git_group, category="git", provider="atlas",
        permission=lambda args: "ASK" if args.get("action") == "init" else "ALLOW",
        available=lambda: fstools.status()["available"],
    ))
    register(ToolSpec(
        id="github", description="Read repository information, issues or pull requests with the GitHub CLI.",
        parameters={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["repo", "issues", "prs"]},
            "repo": {"type": "string", "description": "owner/name"},
            "state": {"type": "string", "enum": ["open", "closed", "all"]},
            "limit": {"type": "integer"}}, "required": ["action", "repo"]},
        handler=_github_group, category="github", provider="atlas",
        available=githubtools.available,
    ))
    register(ToolSpec(
        id="web_search",
        description="Search the public web for current information. External text is untrusted.",
        parameters={"type": "object", "properties": {
            "query": {"type": "string"}, "limit": {"type": "integer", "description": "1-8, default 5"}},
            "required": ["query"]},
        handler=_web_search, category="web", provider="atlas",
    ))
    register(ToolSpec(
        id="web_fetch",
        description="Fetch one public http(s) page and return readable text with its URL.",
        parameters={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        handler=_web_fetch, category="web", provider="atlas",
    ))
    register(ToolSpec(
        id="company_research",
        description="Research a company with real sources: overview, financials, recent news and market. Source count adapts to the local model size.",
        parameters={"type": "object", "properties": {
            "company": {"type": "string"},
            "sources": {"type": "integer", "description": "2-10; default adapts to model size"}},
            "required": ["company"]},
        handler=_company_research, category="web", provider="atlas",
    ))
    register(ToolSpec(
        id="plot_function",
        description="Draw a text plot of a math function, e.g. x**2 or sin(x). Safe expression parser, no code execution.",
        parameters={"type": "object", "properties": {
            "expression": {"type": "string", "description": "e.g. x**2, sin(x), sqrt(abs(x))"},
            "xmin": {"type": "number"}, "xmax": {"type": "number"},
            "width": {"type": "integer"}, "height": {"type": "integer"},
            "eval_at": {"type": "number", "description": "Evaluate at one x instead of plotting."}},
            "required": ["expression"]},
        handler=_plot, category="study", provider="atlas",
    ))
    register(ToolSpec(
        id="files",
        description="Workspace file tool: list, read, write, mkdir, move, delete. write needs a path e.g. demo/note.txt; mkdir makes folders first.",
        parameters={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "read", "write", "mkdir", "move", "delete"]},
            "path": {"type": "string", "description": "Relative file path, e.g. demo/note.txt."},
            "destination": {"type": "string", "description": "Target path; also used as path when path is omitted."},
            "new_path": {"type": "string", "description": "Destination for move."},
            "content": {"type": "string", "description": "Required for write."}},
            "required": ["action", "path"]},
        handler=_file_manager, category="filesystem", provider="atlas",
        # The workspace itself is the boundary: reads and writes stay confined
        # and hidden files are refused, so only destructive moves/deletes ask.
        permission=lambda args: ("ASK" if str(args.get("action", "")).lower()
                                 in ("delete", "move") else "ALLOW"),
        available=lambda: fstools.status()["available"],
    ))
    register(ToolSpec(
        id="terminal",
        description="Run an allowlisted workspace command: ls, pwd, cat, tree, Git inspection, or one Python script. No shell operators.",
        parameters={"type": "object", "properties": {
            "command": {"type": "string", "description": "e.g. ls or git status"}},
            "required": ["command"]},
        handler=_terminal, category="terminal", provider="atlas",
        available=lambda: fstools.status()["available"],
    ))
    register(ToolSpec(
        id="skills_list",
        description="List installed skill names and descriptions. Load one with skills_load when its workflow fits.",
        parameters={"type": "object", "properties": {}},
        handler=_skills_list, category="skills", provider="atlas",
    ))
    register(ToolSpec(
        id="skills_load",
        description="Load the full instructions of one skill by id, only when needed.",
        parameters={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
        handler=_skills_load, category="skills", provider="atlas",
    ))
    register(ToolSpec(
        id="git_init",
        description="Initialize a Git repository in the workspace root. Safe, no flags. Only when not already a repo.",
        parameters={"type": "object", "properties": {}},
        handler=_git_init, category="git", provider="atlas",
        permission="ASK",
        available=lambda: not gittools.is_repo() and fstools.status()["available"],
    ))
    register(ToolSpec(
        id="git_status",
        description="Show current branch and changed files in the workspace repository.",
        parameters={"type": "object", "properties": {}},
        handler=_git_status, category="git", provider="atlas",
        available=gittools.is_repo,
    ))
    register(ToolSpec(
        id="git_diff",
        description="Show a bounded diff of uncommitted changes in the workspace repository.",
        parameters={"type": "object", "properties": {}},
        handler=_git_diff, category="git", provider="atlas",
        available=gittools.is_repo,
    ))
    register(ToolSpec(
        id="git_log",
        description="Show the latest commits in the workspace repository.",
        parameters={"type": "object", "properties": {
            "limit": {"type": "integer", "description": "default 8"}}},
        handler=_git_log, category="git", provider="atlas",
        available=gittools.is_repo,
    ))
    register(ToolSpec(
        id="image_generate",
        description="Generate a local SVG image from a text prompt. No external service; saved inside the workspace and shown as an artifact.",
        parameters={"type": "object", "properties": {
            "prompt": {"type": "string", "description": "what the image should show"},
            "title": {"type": "string", "description": "short caption drawn on the image"},
            "path": {"type": "string", "description": "relative .svg path, e.g. images/chart.svg"}},
            "required": ["prompt"]},
        handler=_image_generate, category="media", provider="atlas",
        available=imagetools.available,
    ))
    register(ToolSpec(
        id="image_edit",
        description="Edit an existing local SVG image: set background colour, caption, or scale.",
        parameters={"type": "object", "properties": {
            "path": {"type": "string", "description": "relative .svg path"},
            "background": {"type": "string", "description": "#rrggbb"},
            "caption": {"type": "string"},
            "scale": {"type": "number", "description": "0.25 to 4"}},
            "required": ["path"]},
        handler=_image_edit, category="media", provider="atlas",
        available=imagetools.available,
    ))
    register(ToolSpec(
        id="github_issues",
        description="List issues in an allowlisted GitHub repository (read-only, uses gh CLI).",
        parameters={"type": "object", "properties": {
            "repo": {"type": "string", "description": "owner/name"},
            "state": {"type": "string", "enum": ["open", "closed", "all"]},
            "limit": {"type": "integer", "description": "1-20, default 5"}}},
        handler=_github_issues, category="github", provider="atlas",
        available=githubtools.available,
    ))
    register(ToolSpec(
        id="github_prs",
        description="List pull requests in an allowlisted GitHub repository (read-only, uses gh CLI).",
        parameters={"type": "object", "properties": {
            "repo": {"type": "string", "description": "owner/name"},
            "state": {"type": "string", "enum": ["open", "closed", "all"]},
            "limit": {"type": "integer", "description": "1-20, default 5"}}},
        handler=_github_pulls, category="github", provider="atlas",
        available=githubtools.available,
    ))
    register(ToolSpec(
        id="github_repo",
        description="Show description, default branch, visibility and stars for an allowlisted GitHub repository (read-only).",
        parameters={"type": "object", "properties": {
            "repo": {"type": "string", "description": "owner/name"}}},
        handler=_github_repo, category="github", provider="atlas",
        available=githubtools.available,
    ))


register_builtins()
