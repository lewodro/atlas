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

## Multi-agent, bridging and privacy

```bash
atlas agents list                          # configured instances
atlas agents create Builder --provider ollama --model qwen2.5:3b
atlas fleet list                           # running Atlas processes
atlas fleet start <id>
atlas fleet goal "Write a shared report"
atlas fleet tournament "Which design is best?"

atlas bridge "explain this carefully"      # local brief → frontier answer
atlas codebridge "build a CLI parser"      # local brief → frontier writes files
atlas codebridge "..." --no-run            # write files, skip execution
atlas privacy "send my personal notes"     # show what would leave the machine
atlas skills forged                        # locally distilled skill recipes
atlas skills forged-install <id>           # promote one into skills/
```

`fleet tournament` scores answers by observable evidence, writes `WINNER.md`
to the united drive and prints the per-agent scores. Forged skills stay local
until you explicitly install them.
