# Troubleshooting

**"configured workspace no longer exists"** — `atlas tools configure --workspace
/path` points at a directory that was moved or deleted. Set it to an existing
folder; file tools are confined to it.

**No models listed** — start the local runtime (`brew services start ollama` or
`ollama serve`) and check `curl http://127.0.0.1:11434/api/tags`. The helper
`scripts/ollama-overnight.sh` starts the server and pre-pulls models.

**"frontier tier is not configured"** — `atlas bridge` and `atlas codebridge`
need all three of `ATLAS_FRONTIER_BASE_URL`, `ATLAS_FRONTIER_API_KEY` and
`ATLAS_FRONTIER_MODEL` in `.env`. Local chat keeps working without them.

**"frontier policy: ..."** — run `atlas privacy "<your text>"` to see the exact
decision and redacted text. Remove secrets or local-only content, or set
`ATLAS_FRONTIER_CONSENT=1` only for content you own.

**Tool says "NEEDS_APPROVAL"** — destructive file moves/deletes and Git init are
`ASK` tools. Approve explicitly in the UI; permissions can be changed with
`atlas tools permissions` and `data/permissions.json`.

**Web fetch refuses a URL** — by design: http(s) only, ports 80/443, public IPs
only, no credentials in URLs. This is the SSRF guard, not a network fault.
