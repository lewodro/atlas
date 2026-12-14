"""Persistent project workspaces, separate from the Atlas installation.

The selected workspace belongs to the active user profile. Agent tools use its
root; the human file explorer has its own OS-permission-based access path.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import config
import profiles

FILE = config.ROOT_DATA / "workspaces.json"
LEGACY_TOOLS = config.ROOT_DATA / "tools.json"


def _id(path: Path) -> str:
    return "w-" + hashlib.sha256(str(path).encode()).hexdigest()[:12]


def _initial_path() -> Path:
    raw = os.getenv("ATLAS_WORKSPACE", "")
    if not raw and LEGACY_TOOLS.exists():
        try:
            raw = json.loads(LEGACY_TOOLS.read_text()).get("workspace", "")
        except (OSError, ValueError):
            pass
    path = Path(raw).expanduser().resolve() if raw else config.DEFAULT_WORKSPACE
    return path if path.is_dir() else config.DEFAULT_WORKSPACE


def _load() -> dict:
    if FILE.exists():
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return data
        except (OSError, ValueError):
            pass
    path = _initial_path()
    return {"items": [{"id": _id(path), "name": path.name, "path": str(path),
                        "opened": int(time.time())}], "active": {}}


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(FILE)


def list_workspaces() -> list[dict]:
    selected = active()["id"]
    return [dict(item, active=item["id"] == selected,
                 exists=Path(item["path"]).is_dir()) for item in _load()["items"]]


def active() -> dict:
    data = _load()
    selected = data.get("active", {}).get(profiles.active())
    return next((item for item in data["items"] if item["id"] == selected), data["items"][0])


def is_primary() -> bool:
    data = _load()
    return active()["id"] == data["items"][0]["id"]


def open_folder(path: str) -> dict:
    root = Path(str(path or "")).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("choose an existing folder")
    data = _load()
    item = next((entry for entry in data["items"] if entry["path"] == str(root)), None)
    if item is None:
        item = {"id": _id(root), "name": root.name, "path": str(root),
                "opened": int(time.time())}
        data["items"].append(item)
    item["opened"] = int(time.time())
    data.setdefault("active", {})[profiles.active()] = item["id"]
    _save(data)
    return item


def create(path: str) -> dict:
    root = Path(str(path or "")).expanduser().resolve()
    if root.exists():
        raise ValueError("folder already exists; use Open Folder")
    if not root.parent.is_dir():
        raise ValueError("parent folder does not exist")
    root.mkdir()
    return open_folder(str(root))


def switch(workspace_id: str) -> dict:
    data = _load()
    item = next((entry for entry in data["items"] if entry["id"] == workspace_id), None)
    if item is None or not Path(item["path"]).is_dir():
        raise ValueError("workspace folder is unavailable")
    data.setdefault("active", {})[profiles.active()] = workspace_id
    item["opened"] = int(time.time())
    _save(data)
    return item


def close(workspace_id: str) -> None:
    data = _load()
    if len(data["items"]) == 1:
        raise ValueError("at least one workspace must remain open")
    data["items"] = [item for item in data["items"] if item["id"] != workspace_id]
    if not data["items"]:
        raise ValueError("unknown workspace")
    for user, selected in list(data.get("active", {}).items()):
        if selected == workspace_id:
            data["active"][user] = data["items"][0]["id"]
    _save(data)


def instructions() -> str:
    """Only the selected project's top-level instructions enter agent context."""
    root = Path(active()["path"])
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = root / name
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 16000:
            return path.read_text(encoding="utf-8", errors="replace")[:12000]
    return ""
