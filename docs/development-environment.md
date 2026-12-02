# Atlas development environment

## Launch

```sh
cd /path/to/atlas
uv sync
npm install
npm run desktop
```

`npm run desktop` starts the Atlas localhost server and opens Electron. The Browser workspace is available in the desktop app. The ordinary web UI remains available with `uv run python server.py`, but it cannot display third-party sites that block iframes.

The terminal panel uses the native shell from `$SHELL`; open it with the terminal button or Command/Ctrl + backtick. `+` creates a second tab, and Shift-clicking `+` chooses a working directory. Sessions survive panel hiding and are scoped to the selected workspace and user. User-entered shell commands are unrestricted by Atlas agent permissions. The agent's `terminal` tool remains restricted by the registry and workspace policy.

The Files workspace can browse the home directory, downloads, mounted drives and any other OS-accessible folder. Directory nodes load only when expanded. The selected agent workspace is a separate scope: opening a file in the human explorer does not grant the agent access to that location.

Open or create projects in Files, then select them from the workspace menu. Chats, project notes, Git context, terminal sessions and permission modes follow the selected workspace. Workspaces persist in the ignored `data/workspaces.json`.

## Browser and Hugging Face

The desktop browser runs remote pages in a separate Electron webview with Node integration disabled, sandboxing enabled, and access to Atlas's loopback server blocked. The address bar accepts HTTPS sites. Hugging Face is the default tab. Browser cookies live in a separate persistent session.

The Downloads panel lists the files in a model or dataset repository. Enter `owner/name`, choose Model or Dataset, set an existing destination directory, then download individual files. It shows repository file sizes and each running job's progress. Duplicate completed files are reused. A Hugging Face token can be saved to the ignored `.env` for private repositories. Cancellation is checked as progress arrives; a blocked network request may delay cancellation. Files in the selected model directory appear in model inventory after refresh where their format is recognizable.

## Models and permissions

Settings → Models lists the Ollama inventory, Hugging Face cache, LM Studio directories and user-added model paths. GGUF files are marked as inference artifacts. A safetensors file is only marked as potentially trainable when a neighboring model config identifies an architecture. Atlas does not assume these files can be loaded by the current inference backend.

Settings → Tools has three modes for the current workspace: ask for every agent tool, use individual tool permissions, or run autonomously in a trusted workspace. An explicit Deny still takes precedence. The modes and individual overrides are stored locally and do not control manual terminal input. Git and GitHub actions are grouped into single agent capabilities. Old action names remain callable for saved workflows.

## Training workspace

A separate sibling `atlas-training` project holds public-safe synthetic examples, validation, MLX QLoRA configuration, baseline evaluation and training scripts. Model weights, adapters, raw/private data, logs and evaluations are ignored by its Git configuration and never enter the Atlas application repository. It is registered as a selectable Atlas workspace. The Training panel reads the selected workspace's baseline, adapter metrics and log. Run its `README.md` commands from that directory.

## Limits

The desktop browser requires Electron; a normal browser cannot render its webview. The current file editor handles text files, and the terminal lives only while the Atlas server process runs. Download jobs also stop when that process exits. Model inventory reads local files and does not guarantee that a listed checkpoint is compatible with MLX or Ollama. The training smoke run is a pipeline check, not evidence of a better agent.
