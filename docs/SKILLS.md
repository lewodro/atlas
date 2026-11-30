# Skills and learned recipes

Skills are short Markdown instruction files in `skills/<id>/SKILL.md` with a
name, description, tags and a tool list. They are loaded only when the request
matches — a small model sees at most one, a large model up to three.

```bash
atlas skills list
atlas skills show <id>
atlas skills enable <id>
atlas skills disable <id>
```

In chat, `/skill` opens the installed skills and `/skill:<id>` narrows the list.
Skills loaded from a request are appended to the compiled prompt after the goal
and tool rules, and trimmed to the model's capacity.

## Forged skills

When a goal completes with verified tool evidence, `skillforge.py` can distill
the successful path into a local recipe. `atlas skills forged` lists recipes
with their score; `atlas skills forged-install <id>` copies one into `skills/`
so it becomes a normal skill. Nothing is installed automatically — the harness
learns locally, but you decide what becomes permanent.
