"""Rule-based limits and completion policy for the agent loop.

Reasoning in Atlas is deterministic where it can be: budgets, retries, dedupe
and the final 'is the goal actually done?' check are rules in the harness, not
instructions the local model might ignore. Models can propose steps; rules
decide whether those steps may run and whether they counted.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import config


@dataclass(frozen=True)
class Limits:
    max_steps: int
    max_retries: int
    observation_chars: int
    time_budget: int
    min_verified: int
    duplicate_limit: int


def for_model(model: str | None = None, tier: str = "local") -> Limits:
    name = str(model or config.MODEL or "").lower()
    small = any(hint in name for hint in ("2b", "3b", "local"))
    return Limits(
        max_steps=_env("ATLAS_LOOP_STEPS", 8 if small else 12, 3, 24),
        max_retries=_env("ATLAS_LOOP_RETRIES", 1, 0, 4),
        observation_chars=_env("ATLAS_OBS_CHARS", 900 if small else 1800, 300, 6000),
        time_budget=_env("ATLAS_LOOP_SECONDS", 240, 30, 1800),
        min_verified=_env("ATLAS_MIN_VERIFIED", 1, 0, 6),
        duplicate_limit=_env("ATLAS_DUP_LIMIT", 2, 1, 5),
    )


def _env(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(int(os.getenv(name, default)), high))
    except ValueError:
        return default


def markers(goal: str) -> list[str]:
    return re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", str(goal or ""))


def evidence(goal: str, tools: list[dict]) -> dict:
    outputs = " ".join(str(item.get("text") or "") for item in tools)
    return {
        "files": [item for item in tools if item["tool"] in ("files", "share")],
        "commands": [item for item in tools if item["tool"] == "terminal"],
        "verified": [item for item in tools if item.get("verified")],
        "failed": [item for item in tools if not item.get("ok", True)],
        "missing_markers": [m for m in markers(goal) if m not in outputs],
    }


def satisfied(goal: str, tools: list[dict], limits: Limits | None = None) -> tuple[bool, str]:
    """Explainable goal check used before any final answer is allowed."""
    limits = limits or for_model()
    found = evidence(goal, tools)
    if not tools:
        return False, "no tool observations"
    if found["failed"]:
        return False, f"{len(found['failed'])} failed tool step(s)"
    if re.search(r"\b(?:write|create|build|generate|edit|fix)\b", str(goal), re.I):
        if not found["files"]:
            return False, "no file operation observed"
    if re.search(r"\b(?:run|execute|launch|test)\b", str(goal), re.I):
        if not found["commands"]:
            return False, "no command execution observed"
    if found["missing_markers"]:
        return False, "missing markers: " + ", ".join(found["missing_markers"][:3])
    if len(found["verified"]) < min(limits.min_verified, len(tools)):
        return False, "not enough verified steps"
    return True, "goal evidence observed"
