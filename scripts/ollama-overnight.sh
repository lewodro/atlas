#!/usr/bin/env bash
# Keep a local Ollama server available for long Atlas runs.
# Usage: scripts/ollama-overnight.sh [model ...]
set -euo pipefail

models=("$@")
if [ ${#models[@]} -eq 0 ]; then
  models=("${ATLAS_MODEL:-qwen2.5:3b}" "nomic-embed-text")
fi

if command -v brew >/dev/null 2>&1 && brew services list 2>/dev/null | grep -q '^ollama'; then
  brew services start ollama >/dev/null 2>&1 || true
elif ! pgrep -x ollama >/dev/null 2>&1; then
  nohup ollama serve >"${ATLAS_DATA_DIR:-./data}/ollama.log" 2>&1 &
fi

for i in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

for model in "${models[@]}"; do
  if ! curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags | grep -q "\"$model\""; then
    echo "pulling $model"
    ollama pull "$model" || true
  fi
done

echo "ollama ready: $(curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags | python3 -c 'import json,sys; print(", ".join(m["name"] for m in json.load(sys.stdin).get("models", [])))')"
