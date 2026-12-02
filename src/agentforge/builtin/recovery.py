"""Interrupted step classification and bound resume/handoff (D17-14)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.builtin.checkpoints import recover_step_result
from agentforge.builtin.profiles import framework_fingerprint
from agentforge.builtin.repository import BuiltinRepository
from agentforge.builtin.tools import TOOLSET_VERSION
from agentforge.storage.models import BuiltinStepRow, BuiltinWaitRow

InterruptedKind = Literal[
    "waiting_user",
    "unsent",
    "succeeded_checkpoint_lag",
    "unknown_side_effect",
    "incompatible",
]


def classify_interrupted_step(
    session: Session,
    *,
    session_id: str,
    logical_step_id: str,
    instance_attempt_id: str | None = None,
) -> dict[str, Any]:
    row = session.scalar(
        select(BuiltinStepRow).where(
            BuiltinStepRow.session_id == session_id,
            BuiltinStepRow.logical_step_id == logical_step_id,
            (
                BuiltinStepRow.instance_attempt_id.is_(None)
                if instance_attempt_id is None
                else BuiltinStepRow.instance_attempt_id == instance_attempt_id
            ),
        )
    )
    if row is None:
        return {"kind": "unsent", "detail": "no_step_row"}
    if row.status == "succeeded":
        return {
            "kind": "succeeded_checkpoint_lag",
            "detail": "reuse_ledger_result",
            "modelCallId": row.model_call_id,
            "toolOperationRef": row.tool_operation_ref,
        }
    if row.status == "waiting":
        wait = session.scalar(
            select(BuiltinWaitRow).where(
                BuiltinWaitRow.session_id == session_id,
                BuiltinWaitRow.status == "open",
            )
        )
        return {
            "kind": "waiting_user",
            "detail": "awaiting_decision",
            "requestId": wait.request_id if wait else None,
        }
    if row.status in {"prepared"}:
        return {"kind": "unsent", "detail": "safe_to_requeue", "stepId": row.id}
    if row.status in {"dispatched", "unknown"}:
        return {
            "kind": "unknown_side_effect",
            "detail": "do_not_replay_with_new_step_id",
            "stepId": row.id,
            "modelCallId": row.model_call_id,
            "toolOperationRef": row.tool_operation_ref,
        }
    return {"kind": "incompatible", "detail": f"status={row.status}"}


def resume_bound_session(
    session: Session,
    *,
    session_ref: str,
    expected_toolset_version: str = TOOLSET_VERSION,
) -> dict[str, Any]:
    repo = BuiltinRepository(session)
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    row = repo.get_session_by_id(view.session_id)
    if row is None:
        return {"status": "failed", "detail": "session row missing"}
    if row.toolset_version != expected_toolset_version:
        return {
            "status": "needs_reconciliation",
            "detail": "toolset_version_mismatch",
            "kind": "incompatible",
        }
    current_fp = framework_fingerprint()
    if row.framework_fingerprint != current_fp:
        return {
            "status": "needs_reconciliation",
            "detail": "framework_fingerprint_mismatch",
            "kind": "incompatible",
        }
    open_wait = session.scalar(
        select(BuiltinWaitRow).where(
            BuiltinWaitRow.session_id == row.id,
            BuiltinWaitRow.status == "open",
        )
    )
    if open_wait is not None:
        return {
            "status": "waiting",
            "detail": "resume_blocked_on_wait",
            "requestId": open_wait.request_id,
            "kind": "waiting_user",
        }
    if row.status in {"quiescing", "stopped"}:
        return {
            "status": "accepted",
            "detail": "session_stopped_or_quiescing",
            "sessionRef": session_ref,
        }
    row.status = "active"
    row.updated_at = datetime.now(UTC)
    repo.append_session_event(
        session_id=row.id, event_type="session.resume", payload={"sessionRef": session_ref}
    )
    session.flush()
    return {
        "status": "accepted",
        "detail": "resume_bound",
        "sessionRef": session_ref,
        "sessionId": row.id,
        "workerEpoch": row.worker_epoch,
    }


def handoff_to_new_attempt(
    session: Session,
    *,
    session_ref: str,
    new_attempt_id: str,
    new_generation: int,
) -> dict[str, Any]:
    """Explicit new attempt — old permits are not reused."""
    repo = BuiltinRepository(session)
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    row = repo.get_session_by_id(view.session_id)
    if row is None:
        return {"status": "failed", "detail": "session row missing"}
    old_attempt = row.instance_attempt_id
    row.instance_attempt_id = new_attempt_id
    row.execution_generation = new_generation
    row.worker_epoch = (row.worker_epoch or 0) + 1
    row.status = "active"
    row.thread_namespace = (
        f"builtin:{row.id}:inst:{row.instance_id}:att:{new_attempt_id}:gen:{new_generation}"
    )
    repo.append_session_event(
        session_id=row.id,
        event_type="session.handoff",
        payload={
            "oldAttemptId": old_attempt,
            "newAttemptId": new_attempt_id,
            "generation": new_generation,
        },
    )
    session.flush()
    return {
        "status": "accepted",
        "detail": "handoff_new_attempt",
        "sessionRef": session_ref,
        "instanceAttemptId": new_attempt_id,
        "executionGeneration": new_generation,
        "note": "old_permits_not_reused",
    }


def close_session(session: Session, *, session_ref: str) -> dict[str, Any]:
    repo = BuiltinRepository(session)
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    row = repo.get_session_by_id(view.session_id)
    if row is None:
        return {"status": "failed", "detail": "session row missing"}
    if row.status not in {"stopped", "failed", "quiescing"}:
        return {
            "status": "failed",
            "detail": "refuse_close_while_active",
            "sessionStatus": row.status,
        }
    row.status = "closed"
    row.closed_at = datetime.now(UTC)
    repo.append_session_event(session_id=row.id, event_type="session.closed", payload={})
    session.flush()
    return {"status": "succeeded", "sessionRef": session_ref}


def rebuild_result_from_ledger(
    session: Session,
    *,
    session_id: str,
    logical_step_id: str,
    instance_attempt_id: str | None = None,
) -> dict[str, Any] | None:
    return recover_step_result(
        session=session,
        session_id=session_id,
        logical_step_id=logical_step_id,
        instance_attempt_id=instance_attempt_id,
    )
