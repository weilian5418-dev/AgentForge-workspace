"""Builtin platform action authorization and wait binding (D17-08)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
from agentforge.permissions.evaluator import EvaluationResult
from agentforge.permissions.platform_actions import (
    ToolSubject,
    consume_platform_once,
    decide_platform_action,
    evaluate_platform_tool_action,
)
from agentforge.storage.models import BuiltinWaitRow, PlatformActionAuthorizationRow

BUILTIN_OPERATION_TYPES = frozenset(
    {
        "builtin.file.list",
        "builtin.file.read",
        "builtin.file.write",
        "builtin.check.run",
        "builtin.ask_user",
        "builtin.finish_work",
    }
)
BUILTIN_AUTHORITY = "platform_builtin"


def build_builtin_action(
    *,
    subject: ToolSubject,
    operation_type: str,
    params: dict[str, Any],
    scope: str,
) -> ActionDescriptor:
    if operation_type not in BUILTIN_OPERATION_TYPES:
        raise ValueError(f"unsupported builtin operation_type: {operation_type}")
    return ActionDescriptor(
        operation_type=operation_type,
        params=params,
        workspace_id=subject.workspace_id,
        workspace_root=subject.workspace_root,
        scope=scope,
        environment_id=None,
        attempt_id=subject.attempt_id,
        generation=subject.generation,
        instance_id=subject.instance_id,
        session_ref=subject.session_ref,
    ).normalized()


def evaluate_builtin_action(
    *,
    descriptor: ActionDescriptor,
    authorization: PlatformActionAuthorizationRow | None,
    mode: Literal["preflight", "execute"] = "execute",
    at: datetime | None = None,
) -> EvaluationResult:
    descriptor = descriptor.normalized()
    if descriptor.operation_type not in BUILTIN_OPERATION_TYPES:
        return EvaluationResult(
            "deny",
            "invalid_operation",
            "builtin branch only authorizes registered builtin.* operations",
        )
    # Reuse shared digest/expiry/once kernel with MCP evaluator after type gate.
    # Temporarily present as mcp.tools.call-compatible evaluation by calling the
    # generalized evaluator path.
    return evaluate_platform_tool_action(
        descriptor=descriptor,
        authorization=authorization,
        mode=mode,
        at=at,
        allowed_operation_types=BUILTIN_OPERATION_TYPES,
        required_authority=BUILTIN_AUTHORITY,
    )


def open_action_wait(
    session: Session,
    *,
    session_id: str,
    descriptor: ActionDescriptor,
    principal: str,
    run_id: str | None,
    role_id: str | None,
    expires_in_seconds: int = 86_400,
) -> dict[str, Any]:
    """Create pending platform_builtin authorization + wait row (idempotent by digest)."""
    digest = action_descriptor_digest(descriptor)
    existing = session.scalar(
        select(PlatformActionAuthorizationRow).where(
            PlatformActionAuthorizationRow.action_digest == digest,
            PlatformActionAuthorizationRow.session_ref == descriptor.session_ref,
            PlatformActionAuthorizationRow.status.in_(("pending", "approved")),
        )
    )
    if existing is not None:
        return {
            "status": "pending" if existing.status == "pending" else existing.status,
            "requestId": existing.id,
            "actionDigest": existing.action_digest,
            "authorizationId": existing.id,
        }

    request_id = f"bauth_{uuid.uuid4().hex[:16]}"
    now = datetime.now(UTC)
    row = PlatformActionAuthorizationRow(
        id=request_id,
        authority=BUILTIN_AUTHORITY,
        requester_principal=principal,
        context_kind="run" if run_id else "admin",
        run_id=run_id,
        role_id=role_id,
        instance_id=descriptor.instance_id,
        attempt_id=descriptor.attempt_id,
        session_ref=descriptor.session_ref,
        workspace_id=descriptor.workspace_id,
        action_digest=digest,
        scope=descriptor.scope,
        action_json={
            "operationType": descriptor.operation_type,
            "params": descriptor.params,
        },
        grant_version=1,
        status="pending",
        expires_at=now + timedelta(seconds=expires_in_seconds),
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.add(
        BuiltinWaitRow(
            id=f"bwait_{uuid.uuid4().hex[:16]}",
            session_id=session_id,
            wait_kind="action_approval",
            request_id=request_id,
            action_digest=digest,
            status="open",
            expires_at=row.expires_at,
        )
    )
    session.flush()
    return {
        "status": "pending",
        "requestId": request_id,
        "actionDigest": digest,
        "authorizationId": request_id,
    }


def resolve_matching_decision(
    session: Session,
    *,
    session_ref: str,
    request_id: str,
    decision: str,
    semantic: str | None = None,
) -> dict[str, Any]:
    _ = semantic
    row = session.get(PlatformActionAuthorizationRow, request_id)
    if row is None:
        return {"status": "failed", "detail": "unknown requestId"}
    if row.session_ref != session_ref:
        return {"status": "failed", "detail": "requestId does not belong to sessionRef"}
    if row.authority != BUILTIN_AUTHORITY:
        return {"status": "failed", "detail": "not a builtin platform authorization"}
    if decision not in {"approve", "reject"}:
        return {"status": "failed", "detail": "decision must be approve|reject"}
    try:
        decide_platform_action(
            row,
            decision=decision,  # type: ignore[arg-type]
            expected_action_digest=row.action_digest,
            decided_by="platform_user",
        )
    except ValueError as exc:
        return {"status": "failed", "detail": str(exc)}

    wait = session.scalar(
        select(BuiltinWaitRow).where(
            BuiltinWaitRow.request_id == request_id,
            BuiltinWaitRow.status == "open",
        )
    )
    if wait is not None:
        wait.status = "resolved"
        wait.resolved_at = datetime.now(UTC)
        wait.decision_version = (wait.decision_version or 0) + 1
    session.flush()
    return {
        "status": "succeeded",
        "requestId": request_id,
        "decision": decision,
        "actionDigest": row.action_digest,
        "receiptRef": f"bdecide_{request_id}",
        "nativeConfirmed": False,
        "detail": "platform_builtin_decision_recorded",
    }


def consume_builtin_authorization(
    row: PlatformActionAuthorizationRow,
    *,
    operation_id: str,
) -> bool:
    if row.authority != BUILTIN_AUTHORITY:
        return False
    return consume_platform_once(row, operation_id=operation_id)
