"""Model capacity profiles: give every connected model a useful, bounded role.

A tiny local model should not be drowned in tools; a frontier model should not
be limited to three actions. Profiles describe how much of the harness each
model can handle, and which skills/tools are worth advertising.
"""

from __future__ import annotations

import os

import config
import prompt

CORE_TOOLS = {"files", "terminal", "web_search", "web_fetch", "share"}
FULL_TOOLS = CORE_TOOLS | {
    "company_research", "plot_function", "skills_list", "skills_load",
    "git_status", "git_diff", "git_log", "git_init",
}


def profile(model: str | None = None, tier: str = "local") -> dict:
    size = prompt.capacity(model, tier)
    frontier = tier == "frontier" or bool(config.FRONTIER_READY)
    return {
        "size": size,
        "prompt_chars": prompt.CAPACITY[size],
        "skill_slots": {"small": 1, "medium": 2, "large": 3}[size],
        "skill_chars": {"small": 600, "medium": 1100, "large": 1800}[size],
        "tools": sorted(CORE_TOOLS if size == "small" else FULL_TOOLS),
        "goal_steps": int(os.getenv("ATLAS_CAPACITY_STEPS", "10")),
        "frontier_code": frontier,
        "tournament": size != "small" or frontier,
        "forged_skills": size != "small",
    }


def skills_for(text: str, model: str | None = None, tier: str = "local") -> list[str]:
    """Role skills plus locally forged recipes, limited by capacity."""
    import orchestrator
    import skillforge

    found = list(orchestrator.plan(text)["skills"])
    if profile(model, tier)["forged_skills"]:
        for row in skillforge.list_forged(12):
            if any(tag in str(text).lower() for tag in row["tags"]):
                found.append(row["id"])
    return list(dict.fromkeys(found))[: profile(model, tier)["skill_slots"]]
