"""`atlas` - one entry point for every command, on every platform.

The checkout has a small `atlas` shell launcher; an installed package gets
this console script instead, so Windows, macOS and Linux all use the same
dispatch:

    atlas                 chat
    atlas web             web UI (opens a browser)
    atlas serve           web UI (no browser; for servers)
    atlas "question"      one-shot answer
    atlas tools list      any tools_cli group
    atlas check           doctor
    atlas test            run the test suite (checkout only)
"""

from __future__ import annotations

import runpy
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path

from version import __version__

HERE = Path(__file__).resolve().parent

USAGE = """atlas - local-first AI agent harness

  atlas                      chat
  atlas "question"           one-shot answer
  atlas web | serve          web UI (serve = no browser)
  atlas check                doctor / status
  atlas tools ...            tools, skills, artifacts, fm, term, agents,
                             goal, workspace, net, company, fs
  atlas models ...           model runtime and egress ledger
  atlas model ...            manifests, artifact hashes, provenance
  atlas agent ...            Atlas ID identities and keys
  atlas payment ...          invoices, settlements, x402
  atlas receipt ...          signed execution receipts
  atlas doctor               check keys, manifests, chains and dependencies
  atlas user | memory ...    profiles and memory
  atlas today | scan         activity snapshot
  atlas sleep                consolidate notes
  atlas bench | eval         measurements
  atlas test                 run the test suite (checkout only)
  atlas --version | help

Everything after a group name is passed through unchanged.
"""

#: group -> module that owns it. `None` means "pass the remaining words as
#: the first arguments of the module" (see _route).
GROUPS: dict[str, str | None] = {
    "web": "server",
    "serve": "server",
    "check": "check",
    "sleep": "consolidate",
    "bench": "bench",
    "eval": "eval",
    "models": "models",
    "tools": "tools_cli",
    "skills": "tools_cli",
    "artifacts": "tools_cli",
    "fm": "tools_cli",
    "term": "tools_cli",
    "agents": "tools_cli",
    "goal": "tools_cli",
    "workspace": "tools_cli",
    "net": "tools_cli",
    "company": "tools_cli",
    "fs": "tools_cli",
    "user": "memory_cli",
    "memory": "memory_cli",
    "model": "protocol_cli",
    "agent": "protocol_cli",
    "payment": "protocol_cli",
    "receipt": "protocol_cli",
    "doctor": "protocol_cli",
}


def _origin(module: str) -> Path:
    """File for a module (or eval/ script) without importing it."""
    if module == "eval":
        return HERE / "eval" / "run_eval.py"
    spec = find_spec(module)
    if spec is None or not spec.origin:
        raise SystemExit(f"atlas: cannot find {module}. Is the install complete?")
    return Path(spec.origin)


def _route(argv: list[str]) -> tuple[Path, list[str]]:
    """Map command words to a script path and its arguments."""
    if not argv:
        return _origin("main"), []
    first, rest = argv[0], argv[1:]

    if first in ("-h", "--help", "help"):
        print(USAGE)
        raise SystemExit(0)
    if first in ("-V", "--version", "version"):
        print(f"atlas {__version__}")
        raise SystemExit(0)

    if first == "test":
        return HERE / "tests", rest

    # Short aliases kept from the original shell launcher.
    if first in ("notes", "remember", "search"):
        flag = {"notes": ["--stats"], "remember": ["--remember"]}.get(first, [])
        return _origin("memory"), [*flag, *rest]
    if first == "use":
        return _origin("models"), ["--use", *rest]
    if first == "seed":
        return _origin("seed"), rest
    if first in ("today", "scan"):
        return _origin("activity"), ["--scan", *rest]

    if first in GROUPS:
        module = GROUPS[first]
        if module == "server":
            return _origin("server"), (["--open"] if first == "web" else []) + rest
        if module == "tools_cli":
            return _origin("tools_cli"), [first, *rest]
        if module == "memory_cli":
            return _origin("memory_cli"), [first, *rest]
        if module == "protocol_cli":
            return _origin("protocol_cli"), [first, *rest]
        return _origin(module), rest

    if first == "--once":
        return _origin("main"), ["--once", *rest]
    if first == "--study":
        return _origin("main"), ["--study", *rest]
    if first.startswith("-"):
        return _origin("main"), argv
    return _origin("main"), ["--once", *argv]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    target, rest = _route(args)

    if target.name == "tests" and target.is_dir():
        loader = unittest.TestLoader()
        suite = loader.discover(str(target))
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1

    sys.argv = ["atlas", *rest]
    runpy.run_path(str(target), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
