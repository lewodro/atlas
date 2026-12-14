# Install

Atlas is one Python package with no build step and no required account. You
need **Python 3.12+**; a local model runtime (Ollama, LM Studio, llama.cpp,
vLLM) is optional until you want to chat.

## The short way

```bash
# macOS / Linux, with uv (recommended: isolated, easy upgrades)
uv tool install atlas-harness

# or with pipx
pipx install atlas-harness

# or plain pip inside a venv
python -m venv ~/.venvs/atlas && . ~/.venvs/atlas/bin/activate
pip install atlas-harness
```

Then:

```bash
atlas --version
atlas web          # opens the local UI at http://localhost:7777
```

Install straight from GitHub while a release is not on PyPI yet:

```bash
uv tool install git+https://github.com/lewodro/atlas
```

## From a checkout (development)

```bash
git clone https://github.com/lewodro/atlas && cd atlas
uv sync
uv run atlas web
```

A checkout keeps `data/` and `notes/` inside the repository. An installed
package never writes into its own installation directory.

## Where your data lives

| Installed | Checkout |
|---|---|
| `~/.atlas/data` | `./data` |
| `~/.atlas/notes` | `./notes` |
| `~/.atlas/.env` | `./.env` |

Override with `ATLAS_HOME` (both dirs), `ATLAS_DATA_DIR`, `ATLAS_NOTES_DIR`
or `ATLAS_VAULT`. Back up `~/.atlas` and you have your memory, chats,
settings and forged skills.

## Choose a model

Local runtimes need no key. Start one and Atlas auto-detects a model:

```bash
ollama serve            # or: brew services start ollama
ollama pull qwen2.5:3b   # small machines; any model works
atlas check             # shows what was found
```

Hosted APIs are optional. Put keys in `~/.atlas/.env` (never in the repo):

```ini
OPENROUTER_API_KEY=...
ATLAS_MODEL_PROVIDER=openrouter
ATLAS_MODEL=...
```

Remote endpoints stay blocked until you pick a hosted preset or set
`ATLAS_ALLOW_REMOTE=1`. `atlas privacy "text"` shows what would be sent.

## Windows

The console script works in PowerShell or cmd:

```powershell
py -3.12 -m pip install atlas-harness
atlas --version
atlas web
```

No shell launcher is needed; `atlas` is a normal Python entry point. If
`atlas` is not on `PATH`, use `py -m cli` from the install directory or add
Python's `Scripts` folder to `PATH`.

## Upgrade and remove

```bash
uv tool upgrade atlas-harness      # or: pipx upgrade atlas-harness
uv tool uninstall atlas-harness    # your ~/.atlas data is kept
```

## Docker

```bash
docker build -t atlas .
docker run --rm -p 7777:7777 -v atlas-data:/home/atlas/.atlas atlas
```

The container runs `atlas serve` (no browser) on `127.0.0.1:7777` inside the
image, published on port 7777. Point `ATLAS_BASE_URL` at a model runtime
reachable from the container, for example `http://host.docker.internal:11434/v1`
on Docker Desktop.

## Publishing (maintainers)

The version lives only in `version.py`; bump it there, then:

```bash
uv build
uv publish            # or: twine upload dist/*
```

`atlas-harness` is the distribution name, `atlas` is the command. Prefer PyPI
trusted publishing from GitHub Actions over storing a token.
