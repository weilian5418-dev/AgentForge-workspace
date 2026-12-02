"""Safe retrieval audit records — never persist raw query secrets (D14-15)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True)
class QueryAuditRecord:
    operation: str
    actor_kind: str
    principal_id: str
    project_id: str
    source_snapshot_id: str | None
    mode: str | None
    query_length: int
    query_digest: str | None
    result_code: str
    authorized_hit_count: int | None
    truncated: bool
    duration_ms: int | None
    created_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "actorKind": self.actor_kind,
            "principalId": self.principal_id,
            "projectId": self.project_id,
            "sourceSnapshotId": self.source_snapshot_id,
            "mode": self.mode,
            "queryLength": self.query_length,
            "queryDigest": self.query_digest,
            "resultCode": self.result_code,
            "authorizedHitCount": self.authorized_hit_count,
            "truncated": self.truncated,
            "durationMs": self.duration_ms,
            "createdAt": self.created_at.isoformat(),
        }


def query_digest(query: str | None) -> str | None:
    """One-way digest for audit; never store the query text."""
    if query is None:
        return None
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


def build_query_audit(
    *,
    operation: str,
    actor_kind: str,
    principal_id: str,
    project_id: str,
    source_snapshot_id: str | None = None,
    mode: str | None = None,
    query: str | None = None,
    result_code: str,
    authorized_hit_count: int | None = None,
    truncated: bool = False,
    duration_ms: int | None = None,
) -> QueryAuditRecord:
    return QueryAuditRecord(
        operation=operation,
        actor_kind=actor_kind,
        principal_id=principal_id,
        project_id=project_id,
        source_snapshot_id=source_snapshot_id,
        mode=mode,
        query_length=len(query) if query is not None else 0,
        query_digest=query_digest(query),
        result_code=result_code,
        authorized_hit_count=authorized_hit_count,
        truncated=truncated,
        duration_ms=duration_ms,
        created_at=datetime.now(UTC),
    )


def redact_for_log(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop fields that may contain secrets or full query text."""
    blocked = {
        "query",
        "text",
        "preview",
        "content",
        "token",
        "authorization",
        "password",
        "secret",
    }
    out: dict[str, Any] = {}
    for key, value in payload.items():
        key_cf = key.casefold()
        if any(b in key_cf for b in blocked):
            out[key] = "<redacted>"
            continue
        if isinstance(value, dict):
            out[key] = redact_for_log(value)
        else:
            out[key] = value
    return out


def coverage_view(
    *,
    eligible: int,
    scanned: int,
    indexed: int,
    excluded: int,
    reason_counts: dict[str, int],
) -> dict[str, Any]:
    """Public coverage — reason codes only, never secret match text."""
    safe_reasons = {
        code: count
        for code, count in reason_counts.items()
        if code and "secret_content" not in code  # keep code, still no values
    }
    return {
        "eligible": eligible,
        "scanned": scanned,
        "indexed": indexed,
        "excluded": excluded,
        "reasonCounts": safe_reasons,
        "schemaVersion": "1",
    }
