---
name: Frontier prompt craft
description: Turn a rough request into a clear brief for a hosted or frontier model
tags: [prompt, prompting, frontier, hosted, model, brief, delegate]
tools: [skills_load]
---

# Frontier prompt craft

Use this when Atlas prepares a request for a hosted model.

1. Preserve the user's actual goal and wording that changes the outcome.
2. State the deliverable, relevant context, constraints, and desired format.
3. Include known facts only. Mark missing information as unknown; never invent sources, files, tests, or credentials.
4. Ask the frontier model for the reasoning or implementation the task needs, then for a concise answer or complete files as appropriate.
5. Give it a checkable success condition. For code, name the expected files and checks. For research, request source links and dates.
6. Keep private paths, secrets, and unrelated memory out of the brief.
7. Send one coherent prompt. Do not add roleplay, filler, or claims that work has already been done.

When asked to write only a prompt, output the prompt for review. When the user asks Atlas to use the frontier model, pass the brief through the configured bridge and label the frontier output.
