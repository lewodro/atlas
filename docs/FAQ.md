# Frequently asked questions

**Do I need an API key?** No. Ollama, LM Studio, llama.cpp and vLLM all work
through an OpenAI-compatible endpoint with no account. Hosted presets are
optional and blocked until selected or `ATLAS_ALLOW_REMOTE=1` is set.

**Does it work on a 2B model?** Yes, with a deliberately small tool catalog.
The harness carries the goal, the stop condition and the tool rules, so the
model only has to choose the next bounded step. See `docs/architecture.md` §4.

**Is the terminal a real shell?** No. `termtools.py` accepts an allowlist of
read-only commands; there is no arbitrary shell execution.

**Where is my data?** Local SQLite (`data/atlas.db`), local Markdown notes,
and gitignored `data/`. Nothing is uploaded by default.

**Can several agents work together?** Yes. Each instance is a separate Atlas
process with its own workspace, model, port and egress ledger, all sharing one
drive (`data/shared`, override with `ATLAS_SHARED_DRIVE`).
