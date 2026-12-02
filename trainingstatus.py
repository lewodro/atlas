"""Read-only view of a selected MLX training workspace."""
from __future__ import annotations

import json
import re
from pathlib import Path

import workspaces

METRIC = re.compile(r"Test loss\s+([0-9]+(?:\.[0-9]+)?), Test ppl\s+([0-9]+(?:\.[0-9]+)?)")


def status() -> dict:
    workspace = workspaces.active()
    root = Path(workspace["path"])
    config_file = root / "configs/smoke.json"
    if not config_file.is_file():
        return {"available": False, "workspace": workspace["name"],
                "message": "Open the atlas-training workspace to view training results."}
    try:
        config = json.loads(config_file.read_text())
    except (OSError, ValueError):
        return {"available": False, "workspace": workspace["name"],
                "message": "Training config could not be read."}
    results = {}
    for name in ("baseline", "adapter"):
        path = root / "evaluations" / f"{name}.txt"
        if path.is_file():
            match = METRIC.search(path.read_text(errors="replace")[-10000:])
            if match:
                results[name] = {"loss": float(match[1]), "perplexity": float(match[2])}
    adapter = (root / str(config.get("adapter_path", "adapters/smoke")) / "adapters.safetensors").resolve()
    if not adapter.is_relative_to(root.resolve()):
        adapter = root / "adapters/smoke/adapters.safetensors"
    log = root / "logs/train-smoke.log"
    log_text = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(errors="replace")[-3500:]) if log.is_file() else ""
    return {"available": True, "workspace": workspace["name"],
            "model": config.get("model"), "data": config.get("data"),
            "iters": config.get("iters"), "batch_size": config.get("batch_size"),
            "results": results, "adapter": {"exists": adapter.is_file(),
                "bytes": adapter.stat().st_size if adapter.is_file() else 0},
            "log": log_text}
