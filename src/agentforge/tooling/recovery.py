"""Cancel, unknown-effect reconcile, and abandoned-attempt recovery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.storage.models import (
    McpAttemptRow,
    McpConnectionLeaseRow,
)
from agentforge.tooling.repository import ToolingRepository

EffectDisposition = Literal["unsent", "known_failure", "unknown", "canceled"]


class RecoveryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CancelResult:
    operation_id: str
    status: str
    status_version: int
    cancel_requested: bool
    disposition: EffectDisposition


@dataclass(frozen=True)
class ReconcileResult:
    operation_id: str
    disposition: EffectDisposition
    status: str
    note: str


def _now() -> datetime:
    return datetime.now(UTC)


def request_cancel(
    session: Session,
    *,
    operation_id: str,
    actor: str,
    reason: str | None = None,
) -> CancelResult:
    """Persist cancel intent. Does not claim remote side effects were rolled back."""
    repo = ToolingRepository(session)
    op = repo.get_operation_for_update(operation_id)
    if op is None:
        raise RecoveryError("operation_not_found", "Operation not found")
    when = _now()
    if op.status in {"succeeded", "failed", "canceled", "rejected"}:
        return CancelResult(
            operation_id=op.id,
            status=op.status,
            status_version=op.status_version,
            cancel_requested=False,
            disposition="canceled" if op.status == "canceled" else "known_failure",
        )

    # Before arm: safe to mark canceled without remote side effects.
    if op.status in {"prepared", "awaiting_decision", "approved", "queued", "claimed"}:
        disposition: EffectDisposition = "unsent"
        op.status = "canceled"
        op.status_version += 1
        op.error_code = "canceled"
        op.updated_at = when
        repo.record_audit(
            action="cancel",
            actor=actor,
            now=when,
            server_id=op.server_id,
            operation_id=op.id,
            reason_code="user_cancel",
            summary={"reason": reason or "", "disposition": disposition},
        )
        return CancelResult(
            operation_id=op.id,
            status=op.status,
            status_version=op.status_version,
            cancel_requested=True,
            disposition=disposition,
        )

    # Armed / running: effect may already have occurred — record cancel request as unknown.
    if op.status in {"dispatch_armed", "running"}:
        disposition = "unknown"
        op.status = "canceled"
        op.status_version += 1
        op.error_code = "cancel_after_arm"
        op.updated_at = when
        repo.record_audit(
            action="cancel",
            actor=actor,
            now=when,
            server_id=op.server_id,
            operation_id=op.id,
            reason_code="cancel_after_arm",
            summary={
                "reason": reason or "",
                "disposition": disposition,
                "note": "Remote side effects not proven rolled back",
            },
        )
        return CancelResult(
            operation_id=op.id,
            status=op.status,
            status_version=op.status_version,
            cancel_requested=True,
            disposition=disposition,
        )

    raise RecoveryError("invalid_status", f"Cannot cancel status={op.status}")


def reconcile_unknown_call(
    session: Session,
    *,
    operation_id: str,
    actor: str,
    manual_disposition: EffectDisposition | None = None,
    note: str | None = None,
) -> ReconcileResult:
    """Reconcile only via registered policy or explicit trusted manual disposition.

    Never accepts a client claim of 'did not execute' as sole proof.
    """
    repo = ToolingRepository(session)
    op = repo.get_operation_for_update(operation_id)
    if op is None:
        raise RecoveryError("operation_not_found", "Operation not found")
    when = _now()

    attempts = list(
        session.scalars(
            select(McpAttemptRow)
            .where(McpAttemptRow.operation_id == operation_id)
            .order_by(McpAttemptRow.attempt_no.desc())
        ).all()
    )
    latest = attempts[0] if attempts else None

    if op.status in {"succeeded", "failed", "rejected"}:
        return ReconcileResult(
            operation_id=op.id,
            disposition="known_failure" if op.status != "succeeded" else "unsent",
            status=op.status,
            note="Already terminal",
        )

    if latest is None or not latest.armed:
        disposition: EffectDisposition = "unsent"
        op.status = "canceled"
        op.error_code = "reconciled_unsent"
        op.status_version += 1
        op.updated_at = when
        repo.record_audit(
            action="recover",
            actor=actor,
            now=when,
            server_id=op.server_id,
            operation_id=op.id,
            reason_code="reconciled_unsent",
            summary={"disposition": disposition},
        )
        return ReconcileResult(
            operation_id=op.id,
            disposition=disposition,
            status=op.status,
            note="Never armed — treated as unsent",
        )

    # Armed without terminal result: unknown unless trusted manual evidence provided.
    if manual_disposition is None:
        disposition = "unknown"
        op.status = "unknown"
        op.error_code = "side_effect_unknown"
        op.status_version += 1
        op.updated_at = when
        latest.effect_certainty = "unknown"
        repo.record_audit(
            action="recover",
            actor=actor,
            now=when,
            server_id=op.server_id,
            operation_id=op.id,
            reason_code="side_effect_unknown",
            summary={"note": note or "Armed without committed result; no automatic retry"},
        )
        # Enqueue a reconcile kind operation for audited follow-up — does not re-call tool.
        request_hash = f"reconcile:{op.id}:{op.status_version}"
        follow = repo.insert_operation(
            kind="reconcile",
            created_by=actor,
            idempotency_domain=f"reconcile:{op.id}",
            idempotency_key=f"v{op.status_version}",
            request_hash=request_hash,
            now=when,
            server_id=op.server_id,
            tool_binding_id=op.tool_binding_id,
            run_id=op.run_id,
            status="prepared",
        )
        _ = follow
        return ReconcileResult(
            operation_id=op.id,
            disposition=disposition,
            status=op.status,
            note="Unknown side effect retained; tool will not be auto-retried",
        )

    if manual_disposition not in {"unsent", "known_failure", "unknown", "canceled"}:
        raise RecoveryError("invalid_disposition", "manual disposition not allowed")
    disposition = manual_disposition
    op.status = (
        "failed"
        if disposition == "known_failure"
        else ("canceled" if disposition in {"unsent", "canceled"} else "unknown")
    )
    op.error_code = f"manual_{disposition}"
    op.status_version += 1
    op.updated_at = when
    latest.effect_certainty = "unknown" if disposition == "unknown" else "none"
    repo.record_audit(
        action="recover",
        actor=actor,
        now=when,
        server_id=op.server_id,
        operation_id=op.id,
        reason_code="manual_reconcile",
        summary={"disposition": disposition, "note": note or ""},
    )
    return ReconcileResult(
        operation_id=op.id,
        disposition=disposition,
        status=op.status,
        note=note or "Trusted manual disposition recorded",
    )


def recover_abandoned_attempt(
    session: Session,
    *,
    lease_stale_after_seconds: int = 300,
    actor: str = "mcp_recovery",
) -> list[str]:
    """Mark armed attempts with expired leases as unknown — never auto re-dispatch tools."""
    when = _now()
    cutoff = when - timedelta(seconds=lease_stale_after_seconds)
    rows = list(
        session.scalars(
            select(McpAttemptRow).where(
                McpAttemptRow.armed.is_(True),
                McpAttemptRow.finished_at.is_(None),
                McpAttemptRow.lease_expires_at.is_not(None),
                McpAttemptRow.lease_expires_at < cutoff,
            )
        ).all()
    )
    recovered: list[str] = []
    repo = ToolingRepository(session)
    for attempt in rows:
        op = repo.get_operation_for_update(attempt.operation_id)
        if op is None or op.status in {"succeeded", "failed", "canceled", "rejected"}:
            continue
        op.status = "unknown"
        op.error_code = "abandoned_attempt"
        op.status_version += 1
        op.updated_at = when
        attempt.effect_certainty = "unknown"
        attempt.finished_at = when
        repo.record_audit(
            action="recover",
            actor=actor,
            now=when,
            server_id=op.server_id,
            operation_id=op.id,
            reason_code="abandoned_attempt",
            summary={"attemptId": attempt.id, "noAutoRetry": True},
        )
        recovered.append(op.id)
    return recovered


def cleanup_owned_connection(
    session: Session,
    *,
    lease_id: str,
    expected_epoch: int,
    expected_domain: str,
    connector_instance_id: str,
) -> dict[str, Any]:
    """Close a connection lease only when epoch/domain/instance match."""
    lease = session.get(McpConnectionLeaseRow, lease_id, with_for_update=True)
    if lease is None:
        raise RecoveryError("lease_not_found", "Connection lease not found")
    if lease.epoch != expected_epoch:
        raise RecoveryError("epoch_mismatch", "Lease epoch mismatch — refusing cleanup")
    if lease.security_domain != expected_domain:
        raise RecoveryError("security_domain_mismatch", "Lease domain mismatch")
    if lease.connector_instance_id != connector_instance_id:
        raise RecoveryError(
            "ownership_unproven",
            "connector_instance_id mismatch — PID-only cleanup forbidden",
        )
    when = _now()
    lease.closed_at = when
    lease.residue_checked_at = when
    return {
        "leaseId": lease.id,
        "closed": True,
        "epoch": lease.epoch,
        "runtimeProcessRef": lease.runtime_process_ref,
    }


def apply_list_changed_invalidation(
    session: Session,
    *,
    snapshot_id: str,
    actor: str,
) -> None:
    """list_changed must stale bindings — never auto-approve a new schema."""
    from agentforge.tooling.catalog import invalidate_catalog

    when = _now()
    invalidate_catalog(session, snapshot_id=snapshot_id, now=when)
    ToolingRepository(session).record_audit(
        action="revoke",
        actor=actor,
        now=when,
        reason_code="list_changed",
        summary={"snapshotId": snapshot_id},
    )
