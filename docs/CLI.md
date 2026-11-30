# CLI reference

Everything the web UI does is also a command. Run `atlas --help` for the
authoritative list; this page collects the everyday paths.

```bash
atlas                         # interactive terminal agent
atlas web                     # start the localhost web UI
atlas tools list              # registered tools and availability
atlas tools status            # workspace and permission state
atlas tools run <id> --args '{"prompt":"..."}'
atlas tools permissions       # ALLOW / ASK / DENY per tool
atlas fs list                 # confined workspace file manager
atlas term "git status"       # allowlisted read-only command
atlas skills list             # installed instruction skills
atlas goal set "..."          # persistent goal for the agent
atlas goal status
atlas models --egress         # redacted outbound ledger
```

Tool arguments are always a JSON object passed with `--args`; the same schema
is advertised to the model and shown in Settings → Tools.
