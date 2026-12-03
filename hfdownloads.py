"""Hugging Face repository browsing and cancellable single-file downloads."""
from __future__ import annotations

import os
import re
import shutil
import threading
import uuid
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.hf_api import RepoFile
from tqdm import tqdm

import providers
import modelinventory

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")


def token() -> str | None:
    return os.getenv("HF_TOKEN") or None


def save_token(secret: str) -> None:
    providers.save_secret("HF_TOKEN", secret)


def listing(repo: str, repo_type: str = "model") -> dict:
    if not REPO.fullmatch(repo) or repo_type not in {"model", "dataset"}:
        raise ValueError("enter a model or dataset repository as owner/name")
    api = HfApi(token=token())
    files = [{"path": item.path, "size": item.size or 0}
             for item in api.list_repo_tree(repo_id=repo, repo_type=repo_type, recursive=True)
             if isinstance(item, RepoFile)]
    return {"repo": repo, "repo_type": repo_type, "files": files,
            "total_bytes": sum(item["size"] for item in files)}


def _worker(job: dict) -> None:
    def progress_bar(*args, **kwargs):
        class Progress(tqdm):
            def update(self, value=1):
                if job["cancel"]:
                    raise InterruptedError("download cancelled")
                result = super().update(value)
                with LOCK:
                    job["completed"] = min(job["total"], self.n)
                return result
        kwargs["disable"] = True
        return Progress(*args, **kwargs)
    try:
        path = hf_hub_download(repo_id=job["repo"], filename=job["file"],
                               repo_type=job["repo_type"], local_dir=job["destination"],
                               token=token(), tqdm_class=progress_bar)
        if job["repo_type"] == "model" and Path(path).suffix.lower() in modelinventory.EXTENSIONS:
            modelinventory.add_path(str(Path(path).parent))
        with LOCK:
            job.update(status="completed", completed=job["total"], path=path)
    except InterruptedError:
        with LOCK:
            job.update(status="cancelled")
    except Exception as exc:
        with LOCK:
            job.update(status="failed", error=str(exc)[:500])


def start(repo: str, file: str, destination: str, repo_type: str = "model") -> dict:
    info = listing(repo, repo_type)
    entry = next((item for item in info["files"] if item["path"] == file), None)
    if not entry:
        raise ValueError("file not found in repository")
    root = Path(destination).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("choose an existing download directory")
    target = (root / file).resolve()
    if not target.is_relative_to(root):
        raise ValueError("invalid file path")
    if target.is_file() and target.stat().st_size == entry["size"]:
        if repo_type == "model" and target.suffix.lower() in modelinventory.EXTENSIONS:
            modelinventory.add_path(str(target.parent))
        return {"status": "completed", "path": str(target), "completed": entry["size"],
                "total": entry["size"], "duplicate": True}
    if shutil.disk_usage(root).free < entry["size"] * 1.1:
        raise ValueError("insufficient free disk space")
    job = {"id": uuid.uuid4().hex[:12], "repo": repo, "repo_type": repo_type,
           "file": file, "destination": str(root), "total": entry["size"],
           "completed": 0, "status": "downloading", "cancel": False, "error": ""}
    with LOCK:
        JOBS[job["id"]] = job
    threading.Thread(target=_worker, args=(job,), daemon=True).start()
    return public(job)


def public(job: dict) -> dict:
    return {key: value for key, value in job.items() if key != "cancel"}


def jobs() -> list[dict]:
    with LOCK:
        return [public(job) for job in JOBS.values()]


def cancel(job_id: str) -> dict:
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise ValueError("download not found")
        if job["status"] == "downloading":
            job["cancel"] = True
            job["status"] = "cancelling"
        return public(job)
