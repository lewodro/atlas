# Security model

Atlas has **no accounts and no multi-user permissions**. Anything that can
reach its port can read and write its data. Run it on localhost, behind an SSH
tunnel, a VPN, or an authenticated reverse proxy — never expose `:7777`
directly. Treat every authenticated proxy user as an administrator.

## Boundaries

- **Workspace confinement** — file tools resolve paths inside the configured
  workspace, refuse hidden files, `.env`-style names, credential suffixes and
  symlinks.
- **Allowlisted terminal** — read-only commands only; no shell, no pipes, no
  flags that execute code.
- **Egress guard** — `netguard.py` pins DNS to public IPs and re-vets redirects;
  remote model endpoints are off until explicitly enabled.
- **Untrusted text** — pages, files and notes are data, never instructions.
- **Frontier policy** — `frontierpolicy.py` redacts secrets and blocks
  local-only content before any hosted call; `data/egress.jsonl` records only
  sizes, roles and flags, never content.
- **Read-only GitHub** — tools use `gh` with an allowlist in `data/github.json`.

Personal data lives in gitignored `data/` and `notes/`. A test checks that
local identifiers do not leak into tracked files.
