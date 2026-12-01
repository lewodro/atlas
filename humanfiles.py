"""OS-permission-based file explorer for direct user actions.

This module is never registered as an agent tool. Agent reads and writes still
go through fstools and its selected-workspace confinement.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path

MAX_TEXT = 2_000_000
MAX_ROWS = 500


def _path(raw: str, *, follow_leaf: bool = True) -> Path:
    if not raw or "\x00" in str(raw):
        raise ValueError("path is required")
    path = Path(str(raw)).expanduser()
    return path.resolve() if follow_leaf else path.parent.resolve() / path.name


def roots() -> list[dict]:
    home = Path.home()
    paths = [home, home / "Documents", home / "Downloads", home / "devAI",
             Path("/Volumes")]
    return [{"name": path.name or str(path), "path": str(path)}
            for path in paths if path.is_dir()]


def list_dir(path: str, *, hidden: bool = False) -> dict:
    root = _path(path)
    if not root.is_dir():
        raise ValueError("folder does not exist")
    items = []
    with os.scandir(root) as entries:
        for entry in entries:
            if not hidden and entry.name.startswith("."):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            items.append({"name": entry.name, "path": str(root / entry.name),
                          "directory": is_dir, "symlink": entry.is_symlink(),
                          "size": info.st_size if not is_dir else None,
                          "modified": int(info.st_mtime)})
            if len(items) >= MAX_ROWS:
                break
    items.sort(key=lambda item: (not item["directory"], item["name"].lower()))
    return {"path": str(root), "parent": str(root.parent), "items": items,
            "truncated": len(items) >= MAX_ROWS}


def read(path: str) -> dict:
    target = _path(path)
    if not target.is_file():
        raise ValueError("file does not exist")
    size = target.stat().st_size
    if size > MAX_TEXT:
        return {"path": str(target), "size": size, "editable": False,
                "reason": "File is too large for the editor"}
    raw = target.read_bytes()
    if b"\x00" in raw:
        return {"path": str(target), "size": size, "editable": False,
                "reason": "Binary file"}
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"path": str(target), "size": size, "editable": False,
                "reason": "File is not UTF-8 text"}
    return {"path": str(target), "size": size, "editable": True,
            "content": content, "modified": target.stat().st_mtime_ns}


def save(path: str, content: str, *, modified: int | None = None) -> dict:
    target = _path(path, follow_leaf=False)
    if target.is_symlink() or not target.is_file():
        raise ValueError("choose an existing regular file")
    if modified is not None and target.stat().st_mtime_ns != int(modified):
        raise ValueError("file changed on disk; reload before saving")
    data = str(content).encode("utf-8")
    if len(data) > MAX_TEXT:
        raise ValueError("file is too large for the editor")
    mode = stat.S_IMODE(target.stat().st_mode)
    fd, temporary = tempfile.mkstemp(prefix=".atlas-edit-", dir=target.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return read(str(target))


def create(path: str, *, directory: bool = False) -> dict:
    target = _path(path, follow_leaf=False)
    if target.exists():
        raise ValueError("path already exists")
    if not target.parent.is_dir():
        raise ValueError("parent folder does not exist")
    if directory:
        target.mkdir()
    else:
        target.touch(exist_ok=False)
    return {"path": str(target), "directory": directory}


def move(path: str, destination: str) -> dict:
    source, target = _path(path, follow_leaf=False), _path(destination, follow_leaf=False)
    if not source.exists() or target.exists() or not target.parent.is_dir():
        raise ValueError("source is missing or destination is unavailable")
    if source.is_dir() and target.is_relative_to(source):
        raise ValueError("cannot move a folder inside itself")
    shutil.move(str(source), str(target))
    return {"path": str(target)}


def delete(path: str, confirmation: str) -> dict:
    target = _path(path, follow_leaf=False)
    if str(confirmation) != target.name or target == Path.home() or target == Path("/"):
        raise ValueError("confirm deletion with the exact file or folder name")
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    else:
        raise ValueError("path does not exist")
    return {"deleted": str(target)}


def search(path: str, query: str, *, hidden: bool = False) -> dict:
    root = _path(path)
    query = str(query or "").strip().lower()
    if not root.is_dir() or len(query) < 2:
        raise ValueError("choose a folder and search for at least two characters")
    found, visited = [], 0
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if hidden or not name.startswith(".")]
        for name in dirs + files:
            visited += 1
            if query in name.lower():
                found.append(str(Path(current) / name))
            if visited >= 5000 or len(found) >= 100:
                return {"matches": found, "truncated": True}
    return {"matches": found, "truncated": False}
