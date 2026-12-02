"""Profile UI overlay helpers (safe editable fields without schema migration)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def profile_ui_path(state_dir: Path, profile_id: str) -> Path:
    safe = "".join(ch for ch in profile_id if ch.isalnum() or ch in {"_", "-"})
    return state_dir.resolve() / "profile-ui" / f"{safe}.json"


def read_profile_ui(state_dir: Path, profile_id: str) -> dict[str, Any]:
    path = profile_ui_path(state_dir, profile_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_profile_ui(state_dir: Path, profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    path = profile_ui_path(state_dir, profile_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = read_profile_ui(state_dir, profile_id)
    current.update({k: v for k, v in payload.items() if v is not None})
    path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current
