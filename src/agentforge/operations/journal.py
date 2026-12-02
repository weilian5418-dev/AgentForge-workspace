"""Local maintenance journal when DB is unavailable (D19-04)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.core.config import Settings


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def journal_path(state_dir: Path | Settings) -> Path:
    root = state_dir.state_dir if isinstance(state_dir, Settings) else Path(state_dir)
    return root / "runtime" / "maintenance_journal.jsonl"


def append_journal_event(
    state_dir: Path | Settings,
    *,
    event_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Append non-secret maintenance metadata. Never self-approves from this file."""
    path = journal_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe = {
        k: v
        for k, v in payload.items()
        if k.lower() not in {"password", "secret", "api_token", "database_url", "dsn"}
    }
    record = {
        "at": _now(),
        "eventType": event_type,
        "payload": safe,
    }
    body = json.dumps(record, ensure_ascii=False, sort_keys=True)
    record["contentHash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return record


def read_journal_tail(state_dir: Path | Settings, *, limit: int = 50) -> list[dict[str, Any]]:
    path = journal_path(state_dir)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            out.append({"eventType": "corrupt_line", "raw": line[:200]})
    return out
