"""User-controlled interactive terminal sessions, separate from agent tools."""

from __future__ import annotations

import atexit
import os
import signal
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path

try:  # POSIX only; Windows has no pty/termios/fcntl
    import fcntl
    import pty
    import termios
except ImportError:  # pragma: no cover - exercised on Windows
    fcntl = pty = termios = None

SUPPORTED = pty is not None

import config
import profiles
import workspaces

MAX_BUFFER = 1_000_000
SESSIONS: dict[str, "Session"] = {}
LOCK = threading.RLock()


class Session:
    def __init__(self, cwd: str, user: str, workspace_id: str, cols: int = 100,
                 rows: int = 30) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.cwd = cwd
        self.user = user
        self.workspace_id = workspace_id
        self.cols = max(20, min(int(cols), 400))
        self.rows = max(5, min(int(rows), 150))
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.start = 0
        self.master, slave = pty.openpty()
        self.resize(self.cols, self.rows)
        env = dict(os.environ)
        env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor",
                    "ATLAS_WORKSPACE": cwd, "ATLAS_PROFILE": user})
        shell = os.getenv("SHELL") or "/bin/zsh"
        if not Path(shell).is_file():
            shell = "/bin/sh"
        self.process = subprocess.Popen(
            [sys.executable, str(config.ROOT / "pty_worker.py"), shell],
            stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
            start_new_session=True, close_fds=True,
        )
        os.close(slave)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                break
            if not data:
                break
            with self.lock:
                self.buffer.extend(data)
                if len(self.buffer) > MAX_BUFFER:
                    removed = len(self.buffer) - MAX_BUFFER
                    del self.buffer[:removed]
                    self.start += removed

    def read(self, cursor: int = 0) -> dict:
        with self.lock:
            cursor = max(self.start, min(int(cursor), self.start + len(self.buffer)))
            chunk = bytes(self.buffer[cursor - self.start:])
            next_cursor = self.start + len(self.buffer)
        return {"id": self.id, "output": chunk.decode("utf-8", errors="replace"),
                "cursor": next_cursor, "running": self.process.poll() is None,
                "exit_code": self.process.poll(), "cwd": self.cwd}

    def write(self, data: str) -> None:
        if self.process.poll() is not None:
            raise ValueError("terminal has exited")
        os.write(self.master, str(data).encode("utf-8"))

    def resize(self, cols: int, rows: int) -> None:
        self.cols = max(20, min(int(cols), 400))
        self.rows = max(5, min(int(rows), 150))
        fcntl.ioctl(self.master, termios.TIOCSWINSZ,
                    struct.pack("HHHH", self.rows, self.cols, 0, 0))

    def close(self) -> None:
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        os.close(self.master)


def create(cwd: str | None = None, cols: int = 100, rows: int = 30) -> dict:
    if not SUPPORTED:
        raise RuntimeError("the interactive terminal needs a POSIX system "
                           "(macOS or Linux)")
    root = Path(workspaces.active()["path"])
    chosen = Path(cwd).expanduser().resolve() if cwd else root
    if not chosen.is_dir():
        raise ValueError("terminal working directory does not exist")
    session = Session(str(chosen), profiles.active(), workspaces.active()["id"], cols, rows)
    with LOCK:
        SESSIONS[session.id] = session
    return {"id": session.id, "cwd": session.cwd, "workspace_id": session.workspace_id,
            "running": True}


def _own(session_id: str) -> Session:
    with LOCK:
        session = SESSIONS.get(session_id)
    if not session or session.user != profiles.active() or session.workspace_id != workspaces.active()["id"]:
        raise ValueError("terminal is unavailable in this workspace")
    return session


def list_sessions() -> list[dict]:
    with LOCK:
        sessions = list(SESSIONS.values())
    return [{"id": item.id, "cwd": item.cwd, "running": item.process.poll() is None}
            for item in sessions
            if item.user == profiles.active() and item.workspace_id == workspaces.active()["id"]]


def read(session_id: str, cursor: int = 0) -> dict:
    return _own(session_id).read(cursor)


def write(session_id: str, data: str) -> None:
    _own(session_id).write(data)


def resize(session_id: str, cols: int, rows: int) -> None:
    _own(session_id).resize(cols, rows)


def close(session_id: str) -> None:
    session = _own(session_id)
    with LOCK:
        SESSIONS.pop(session_id, None)
    session.close()


def _shutdown() -> None:
    with LOCK:
        sessions = list(SESSIONS.values())
        SESSIONS.clear()
    for session in sessions:
        try:
            session.close()
        except OSError:
            pass


atexit.register(_shutdown)
