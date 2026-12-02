"""Backup storage backends (D19-10)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Literal

BackendKind = Literal["local_directory", "unavailable", "unsupported"]


class StorageBackendError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def select_storage_backend(kind: BackendKind, *, root: Path | None = None) -> dict[str, Any]:
    if kind == "unavailable":
        return {"kind": kind, "usable": False, "detail": "no secure backend configured"}
    if kind == "unsupported":
        return {"kind": kind, "usable": False, "detail": "requested backend not supported"}
    if kind == "local_directory":
        if root is None:
            return {"kind": kind, "usable": False, "detail": "root path required"}
        root.mkdir(parents=True, exist_ok=True)
        return {
            "kind": kind,
            "usable": True,
            "root": str(root.resolve()),
            "note": "local directory is not off-site disaster recovery",
        }
    return {"kind": "unsupported", "usable": False, "detail": f"unknown kind {kind}"}


def store_file(*, backend: dict[str, Any], source: Path, relative_name: str) -> Path:
    if not backend.get("usable"):
        raise StorageBackendError("backend_unusable", str(backend.get("detail")))
    if backend.get("kind") != "local_directory":
        raise StorageBackendError("unsupported", f"cannot store via {backend.get('kind')}")
    dest = Path(backend["root"]) / relative_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not source.is_file():
        raise StorageBackendError("source_missing", str(source))
    # Atomic-ish replace
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    shutil.copyfile(source, tmp)
    tmp.replace(dest)
    return dest


def resume_interrupted_store(*, dest: Path, source: Path) -> dict[str, Any]:
    """If a .tmp sibling exists, finish replace; never log secret paths beyond names."""
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    if tmp.is_file():
        tmp.replace(dest)
        return {"resumed": True, "dest": str(dest)}
    if dest.is_file():
        return {"resumed": False, "alreadyPresent": True, "dest": str(dest)}
    if source.is_file():
        shutil.copyfile(source, tmp)
        tmp.replace(dest)
        return {"resumed": True, "dest": str(dest)}
    raise StorageBackendError("cannot_resume", "no tmp, dest, or source available")
