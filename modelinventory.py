"""Read-only inventory of local inference models and training checkpoints."""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from pathlib import Path

import config

PATHS_FILE = config.ROOT_DATA / "model_paths.json"
EXTENSIONS = {".gguf", ".safetensors"}
PATHS_LOCK = threading.RLock()


def paths() -> list[str]:
    try:
        saved = json.loads(PATHS_FILE.read_text())
    except (OSError, ValueError):
        saved = []
    return [str(Path(path).expanduser().resolve()) for path in saved if isinstance(path, str)]


def add_path(path: str) -> list[str]:
    chosen = Path(path).expanduser().resolve()
    if not chosen.is_dir():
        raise ValueError("model path must be a directory")
    with PATHS_LOCK:
        entries = list(dict.fromkeys([*paths(), str(chosen)]))
        PATHS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary = PATHS_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(entries, indent=2) + "\n")
        temporary.replace(PATHS_FILE)
        return entries


def _ollama() -> list[dict]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as response:
            items = json.load(response).get("models", [])
    except (OSError, ValueError):
        return []
    result = []
    for item in items:
        details = item.get("details") or {}
        capabilities = item.get("capabilities") or []
        result.append({
            "name": item.get("name"), "source": "Ollama", "backend": "Ollama",
            "format": details.get("format"), "architecture": details.get("family"),
            "parameters": details.get("parameter_size"), "quantization": details.get("quantization_level"),
            "context_length": details.get("context_length"), "size": item.get("size"),
            "location": str(Path.home() / ".ollama/models"), "digest": item.get("digest"),
            "tools": "tools" in capabilities, "trainable": False,
            "training_note": "Quantized Ollama files are inference artifacts; use original trainable weights.",
        })
    return result


def _directory_roots() -> list[Path]:
    home = Path.home()
    roots = [home / ".cache/huggingface/hub", home / ".cache/lm-studio/models",
             home / ".lmstudio/models", *map(Path, paths())]
    return list(dict.fromkeys(root for root in roots if root.is_dir()))


def _local_models() -> list[dict]:
    result = []
    seen = set()
    for root in _directory_roots():
        # A bounded walk avoids freezing on large external drives.
        for current, dirs, files in os.walk(root):
            relative_depth = len(Path(current).relative_to(root).parts)
            if relative_depth >= 5:
                dirs[:] = []
            dirs[:] = [name for name in dirs if not name.startswith(".") and name not in {"blobs", "trees", ".git"}]
            directory = Path(current)
            config_path = directory / "config.json"
            meta = {}
            if config_path.is_file():
                try:
                    meta = json.loads(config_path.read_text())
                except (OSError, ValueError):
                    pass
            weight_files = [directory / name for name in files if name.endswith('.safetensors')]
            if weight_files:
                identity = str(directory.resolve())
                if identity not in seen:
                    seen.add(identity)
                    repository = next((part.removeprefix('models--').replace('--', '/')
                                       for part in directory.parts if part.startswith('models--')), None)
                    quant = meta.get('quantization_config') or {}
                    result.append({
                        'name': repository or directory.name,
                        'source': 'Hugging Face cache' if 'huggingface' in str(root) else 'Local directory',
                        'backend': 'MLX / Transformers (check architecture)',
                        'format': 'safetensors', 'architecture': meta.get('model_type'),
                        'parameters': None, 'quantization': quant.get('quant_method') or quant.get('bits'),
                        'context_length': meta.get('max_position_embeddings'),
                        'size': sum(file.stat().st_size for file in weight_files),
                        'location': str(directory), 'files': len(weight_files), 'tools': None,
                        'trainable': bool(meta.get('model_type')) and not quant,
                        'training_note': 'Quantized weights require a compatible adapter training backend' if quant
                            else 'Inspect architecture and license before training',
                    })
            for filename in files:
                file = directory / filename
                if file.suffix.lower() != '.gguf' or not file.is_file():
                    continue
                identity = str(file.resolve())
                if identity in seen:
                    continue
                seen.add(identity)
                gguf = file.suffix.lower() == ".gguf"
                repository = next((part.removeprefix("models--").replace("--", "/")
                                   for part in directory.parts if part.startswith("models--")), None)
                result.append({
                    "name": (repository or directory.name) if filename.startswith("model") else filename,
                    "source": "Hugging Face cache" if "huggingface" in str(root) else "Local directory",
                    "backend": "llama.cpp / Ollama" if gguf else "MLX / Transformers (check architecture)",
                    "format": file.suffix[1:], "architecture": meta.get("model_type"),
                    "parameters": None, "quantization": None, "context_length": meta.get("max_position_embeddings"),
                    "size": file.stat().st_size, "location": str(file), "tools": None,
                    "trainable": not gguf and bool(meta.get("model_type")),
                    "training_note": "Inspect architecture and license before training" if not gguf
                        else "GGUF is an inference artifact, not a trainable checkpoint",
                })
    return result


def discover() -> dict:
    models = _ollama() + _local_models()
    return {"models": models, "paths": paths(), "count": len(models)}
