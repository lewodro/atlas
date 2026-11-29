"""Decide what may be sent to a frontier API.

Users asked for an agentic harness that can do work a hosted model should not
be trusted with, while still using hosted models for the parts they are good
at. This module makes that boundary explicit and local:

  allow   - normal request
  redact  - local-only details replaced before egress
  block   - never send; keep the work on local tools/models
  consent - sensitive but user-approved (ATLAS_FRONTIER_CONSENT=1)

The check runs before bridge/codebridge calls. Nothing here blocks local
models or local tools.
"""

from __future__ import annotations

import os
import re

# Patterns that must never leave the machine by default.
SECRET = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|"
    r"(?:password|passwd|api[_-]?key|secret|token)\s*[:=]\s*\S+)", re.I,
)
LOCAL_ONLY = re.compile(
    r"\b(?:my (?:memory|notes|diary|password)|personal notes|private key|"
    r"credentials|\.env|id_rsa|bank account|salary|medical record|health record|"
    r"local only|do not send|offline only|never upload)\b", re.I,
)
STRICT = re.compile(
    r"\b(?:personal|private|confidential|financial|medical|legal|hr|employee)\b", re.I,
)


def mode() -> str:
    return os.getenv("ATLAS_FRONTIER_POLICY", "balanced").lower()


def redact(text: str) -> str:
    return SECRET.sub("[REDACTED]", str(text or ""))


def check(text: str) -> dict:
    value = str(text or "")
    flags = []
    if SECRET.search(value):
        flags.append("secret")
    if LOCAL_ONLY.search(value):
        flags.append("local-only")
    if STRICT.search(value) and mode() == "strict":
        flags.append("strict-topic")
    if not flags:
        return {"decision": "allow", "reason": "no sensitive markers", "flags": []}
    if "local-only" in flags or "secret" in flags:
        decision = "consent" if (
            os.getenv("ATLAS_FRONTIER_CONSENT", "") == "1" and "secret" not in flags
        ) else ("redact" if "secret" in flags and "local-only" not in flags else "block")
    else:
        decision = "consent" if os.getenv("ATLAS_FRONTIER_CONSENT", "") == "1" else "block"
    reasons = {
        "redact": "secrets removed before egress",
        "block": "requested content is marked local-only or sensitive",
        "consent": "sensitive content with explicit local consent",
    }
    return {"decision": decision, "reason": reasons[decision], "flags": flags}


def prepare(text: str) -> tuple[str | None, dict]:
    """Return (text safe to send or None, decision details)."""
    verdict = check(text)
    verdict["redacted"] = False
    if verdict["decision"] == "allow":
        return str(text), verdict
    if verdict["decision"] == "redact":
        return redact(text), {**verdict, "redacted": True}
    if verdict["decision"] == "consent":
        return redact(text), {**verdict, "redacted": True}
    return None, verdict
