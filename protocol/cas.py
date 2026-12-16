"""Content-addressed storage for Atlas model artifacts.

Objects live at ``objects/<sha256[0:2]>/<sha256>``. A file is only admitted
after its bytes hash to the name it is stored under, and every download is
verified before it is written into the store. This is integrity, not
availability: a healthy local object does not promise a permanent mirror.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable

from .canonical import sha256_file
from .manifest import ManifestError, _safe_relpath
from .net import open_url

USER_AGENT = "atlas-protocol/1"


class StoreError(RuntimeError):
    pass


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser()
        self.objects = self.root / "objects"
        self.objects.mkdir(parents=True, exist_ok=True)

    def path_for(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise StoreError("invalid sha256")
        return self.objects / digest[:2] / digest

    def has(self, digest: str) -> bool:
        path = self.path_for(digest)
        return path.is_file() and sha256_file(path) == digest

    def add_file(self, source: str | Path) -> tuple[str, int]:
        source = Path(source)
        digest = sha256_file(source)
        target = self.path_for(digest)
        if target.exists():
            if sha256_file(target) != digest:
                raise StoreError(f"corrupt object already present: {target}")
            return digest, target.stat().st_size
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".incoming-")
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            if sha256_file(temporary) != digest:
                raise StoreError("source changed while being copied")
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return digest, target.stat().st_size

    def open(self, digest: str) -> bytes:
        path = self.path_for(digest)
        if not path.is_file():
            raise StoreError(f"object not found: {digest}")
        data = path.read_bytes()
        if sha256_file(path) != digest:
            raise StoreError(f"object is corrupt: {digest}")
        return data

    def fetch(self, digest: str, url: str, timeout: float = 60.0) -> Path:
        """Download and verify a single object. Never trust the transport."""
        target = self.path_for(digest)
        if self.has(digest):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".download-")
        os.close(fd)
        try:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme in ("", "file"):
                source = Path(urllib.parse.unquote(parsed.path) if parsed.scheme == "file" else url)
                with source.open("rb") as handle, open(temporary, "wb") as out:
                    shutil.copyfileobj(handle, out, length=1024 * 1024)
            else:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with open_url(request, timeout=timeout) as response, open(temporary, "wb") as out:
                    shutil.copyfileobj(response, out, length=1024 * 1024)
            actual = sha256_file(temporary)
            if actual != digest:
                raise StoreError(
                    f"download rejected: expected {digest}, received {actual}"
                )
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return target

    def materialize(self, manifest: dict, destination: str | Path,
                    mirrors: Iterable[str] = ()) -> dict:
        """Place verified artifacts in ``destination`` using the manifest paths.

        Missing objects are fetched from ``mirrors``; each mirror may contain
        ``{sha256}`` and ``{path}`` placeholders. A mismatch aborts the copy.
        """
        base = Path(destination)
        base.mkdir(parents=True, exist_ok=True)
        written = 0
        for record in [*manifest["weights"], *manifest.get("adapters", []),
                       *manifest.get("extras", [])]:
            digest = record["sha256"]
            relative = _safe_relpath(record["path"])
            if not self.has(digest):
                fetched = False
                for template in mirrors:
                    url = template.replace("{sha256}", digest).replace("{path}", relative)
                    try:
                        self.fetch(digest, url)
                        fetched = True
                        break
                    except Exception:
                        continue
                if not fetched:
                    raise StoreError(f"no mirror could supply {relative} ({digest})")
            source = self.path_for(digest)
            target = base / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if sha256_file(target) != digest:
                raise StoreError(f"materialized file failed verification: {relative}")
            written += 1
        return {"ok": True, "written": written, "directory": str(base)}

    def stats(self) -> dict:
        objects = [p for p in self.objects.glob("*/*") if p.is_file()]
        return {
            "root": str(self.root),
            "objects": len(objects),
            "bytes": sum(p.stat().st_size for p in objects),
        }
