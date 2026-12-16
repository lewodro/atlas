"""Content-addressed distribution: mirrors, fetch and reconstruction.

Integrity and availability are different claims. A manifest proves *what*
the bytes are; a mirror only says where a copy can be tried. Every fetch is
hashed before it is admitted, so a hostile mirror can cause a failed fetch
but never a corrupt model directory.

Supported location kinds:

    http(s)  a file server; ``{sha256}`` and ``{path}`` expand per artifact
    file     a local directory or file:// base
    ipfs     an IPFS CID, fetched through an explicit gateway
    hf       a Hugging Face repository (integrity still checked by hash)
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .cas import Store
from .manifest import verify_artifacts


class DistributionError(RuntimeError):
    pass


def _join(base: str, path: str, digest: str) -> str:
    if "{sha256}" in base or "{path}" in base:
        return base.replace("{sha256}", digest).replace("{path}", path)
    return base.rstrip("/") + "/" + path


def mirror_templates(manifest: dict, gateway: str | None = None) -> list[str]:
    """Turn manifest locations into fetch templates for the object store."""
    templates: list[str] = []
    for location in manifest.get("locations", []):
        kind = str(location.get("kind", "")).lower()
        uri = str(location.get("uri", "")).strip()
        if not uri:
            continue
        if kind in {"http", "https"}:
            templates.append(_join(uri, "{path}", "{sha256}"))
        elif kind == "file":
            base = uri[7:] if uri.startswith("file://") else uri
            templates.append(str(Path(base).expanduser() / "{path}"))
        elif kind == "hf":
            # A repository id plus an optional revision.
            revision = location.get("revision", "main")
            templates.append(
                f"https://huggingface.co/{uri}/resolve/{revision}/{{path}}"
            )
        elif kind == "ipfs":
            if not gateway:
                continue
            cid = uri[7:] if uri.startswith("ipfs://") else uri
            templates.append(gateway.rstrip("/") + "/" + cid + "/{path}")
    return templates


def fetch(manifest: dict, destination: str | Path, store: Store,
          extra_mirrors: Iterable[str] = (), gateway: str | None = None) -> dict:
    """Materialize every artifact, verifying each byte against the manifest."""
    templates = [*extra_mirrors, *mirror_templates(manifest, gateway)]
    if not templates:
        raise DistributionError(
            "no artifact locations; pass --mirror or add a location to the manifest"
        )
    store.materialize(manifest, destination, templates)
    result = verify_artifacts(manifest, destination)
    if not result["ok"]:
        raise DistributionError(result["reason"])
    return {"ok": True, "directory": str(destination), **result}


def reconstruct(manifest: dict, source: str | Path, destination: str | Path) -> dict:
    """Copy a local model directory into a verified reconstruction."""
    source = Path(source)
    destination = Path(destination)
    for record in [*manifest["weights"], *manifest.get("adapters", []),
                   *manifest.get("extras", [])]:
        target = destination / record["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / record["path"]).read_bytes())
    result = verify_artifacts(manifest, destination)
    if not result["ok"]:
        raise DistributionError(result["reason"])
    return {"ok": True, "directory": str(destination), **result}
