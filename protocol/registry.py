"""Local registry of manifests and chain publications.

This is a convenience index, not the source of truth. Any verifier can work
from a manifest file and the chain directly; the registry just makes the
Studio and the CLI pleasant to use.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from . import manifest as manifests
from .paths import registry_dir

LOCK = threading.Lock()


class Registry:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else registry_dir()
        self.manifests_dir = self.root / "manifests"
        self.publications_file = self.root / "publications.jsonl"
        self.manifests_dir.mkdir(parents=True, exist_ok=True)

    def add_manifest(self, document: dict) -> Path:
        manifests.validate(document)
        target = self.manifests_dir / f"{document['release_id']}.json"
        with LOCK:
            target.write_text(
                json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        return target

    def get_manifest(self, release_id: str) -> dict | None:
        path = self.manifests_dir / f"{release_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def manifests(self) -> list[dict]:
        rows = []
        for path in sorted(self.manifests_dir.glob("*.json")):
            try:
                rows.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        rows.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return rows

    def add_publication(self, record: dict) -> None:
        with LOCK:
            with self.publications_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")

    def publications(self, release_id: str | None = None,
                     chain: str | None = None) -> list[dict]:
        if not self.publications_file.is_file():
            return []
        rows = []
        for line in self.publications_file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if release_id and row.get("release_id") != release_id:
                continue
            if chain and row.get("chain") != chain:
                continue
            rows.append(row)
        return rows
