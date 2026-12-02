"""Persist cleanup previews / operations in process + optional state_dir."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from agentforge.contracts.lifecycle import CleanupOperationView, CleanupPreviewView

_LOCK = threading.Lock()
_PREVIEWS: dict[str, dict[str, Any]] = {}
_OPS: dict[str, dict[str, Any]] = {}


class LifecycleRepository:
    def __init__(self, state_dir: Path | None = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else None

    def save_preview(self, preview: CleanupPreviewView) -> CleanupPreviewView:
        payload = preview.model_dump(mode="json", by_alias=True)
        with _LOCK:
            _PREVIEWS[preview.preview_id] = payload
        self._write("cleanup_previews", preview.preview_id, payload)
        return preview

    def get_preview(self, preview_id: str) -> CleanupPreviewView | None:
        with _LOCK:
            raw = _PREVIEWS.get(preview_id)
        if raw is None and self.state_dir:
            raw = self._read("cleanup_previews", preview_id)
        return CleanupPreviewView.model_validate(raw) if raw else None

    def save_operation(self, op: CleanupOperationView) -> CleanupOperationView:
        payload = op.model_dump(mode="json", by_alias=True)
        with _LOCK:
            _OPS[op.operation_id] = payload
        self._write("cleanup_operations", op.operation_id, payload)
        return op

    def get_operation(self, operation_id: str) -> CleanupOperationView | None:
        with _LOCK:
            raw = _OPS.get(operation_id)
        if raw is None and self.state_dir:
            raw = self._read("cleanup_operations", operation_id)
        return CleanupOperationView.model_validate(raw) if raw else None

    def _write(self, kind: str, key: str, payload: dict[str, Any]) -> None:
        if self.state_dir is None:
            return
        path = self.state_dir / "lifecycle" / kind
        path.mkdir(parents=True, exist_ok=True)
        out = path / f"{key}.json"
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(out)

    def _read(self, kind: str, key: str) -> dict[str, Any] | None:
        if self.state_dir is None:
            return None
        path = self.state_dir / "lifecycle" / kind / f"{key}.json"
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None


def reset_lifecycle_store_for_tests() -> None:
    with _LOCK:
        _PREVIEWS.clear()
        _OPS.clear()
