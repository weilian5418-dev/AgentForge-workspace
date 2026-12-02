"""Required audit facts vs best-effort observation (D18-04)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.storage.event_log import append_fact


class AuditError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# In-process observation drop counter — not a business ledger.
_OBSERVATION_DROPS: list[dict[str, Any]] = []


def append_required_audit(
    session: Session,
    *,
    run_id: str | None,
    event_type: str,
    payload: dict[str, Any],
    actor_ref: str,
    action_digest: str | None = None,
) -> Any:
    """Persist required audit with the domain transaction.

    When run_id is None, writes an admin audit row via session.add of a dict-like
    marker table if available; otherwise raises so high-risk dispatch cannot proceed
    without a ledger.
    """
    safe = {k: v for k, v in payload.items() if k.lower() not in {"secret", "token", "password"}}
    safe["actorRef"] = actor_ref
    if action_digest:
        safe["actionDigest"] = action_digest
    safe.setdefault("auditedAt", datetime.now(UTC).isoformat().replace("+00:00", "Z"))

    if run_id:
        return append_fact(session, run_id, event_type, safe)

    # Admin / directory actions without a Run — use admin_audit_events when migrated.
    from agentforge.storage import models as storage_models

    row_cls = getattr(storage_models, "AdminAuditEventRow", None)
    if row_cls is None:
        raise AuditError(
            "audit_unavailable",
            "admin audit table unavailable; refuse high-risk action without ledger",
        )
    row = row_cls(
        audit_id="aud_" + uuid.uuid4().hex,
        actor_ref=actor_ref,
        event_type=event_type,
        payload=safe,
        action_digest=action_digest,
        request_id=safe.get("requestId"),
    )
    session.add(row)
    session.flush()
    return row


def link_domain_fact(
    *,
    domain_event_id: str,
    operation_id: str | None = None,
    attempt_id: str | None = None,
) -> dict[str, str]:
    """Associate observation to existing operation/attempt — no second business terminal state."""
    link = {"domainEventId": domain_event_id}
    if operation_id:
        link["operationId"] = operation_id
    if attempt_id:
        link["operationAttemptId"] = attempt_id
    return link


def record_observation_drop(
    *,
    reason: str,
    component: str,
    detail: str | None = None,
) -> dict[str, Any]:
    """Best-effort: exporter/trace failure must not rewrite business outcomes."""
    entry = {
        "reason": reason,
        "component": component,
        "detail": detail,
        "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    _OBSERVATION_DROPS.append(entry)
    if len(_OBSERVATION_DROPS) > 1000:
        del _OBSERVATION_DROPS[:-500]
    return entry


def observation_drop_snapshot() -> list[dict[str, Any]]:
    return list(_OBSERVATION_DROPS)
