"""Platform-tool authorization branch (D16) — no native_confirmed fiction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
from agentforge.permissions.evaluator import EvaluationResult
from agentforge.storage.models import PlatformActionAuthorizationRow
from agentforge.tooling.contracts import ToolActionParams

PlatformDecision = Literal["approve", "reject"]
PlatformAuthStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "consumed",
    "revoked",
    "expired",
]


@dataclass(frozen=True)
class ToolSubject:
    """Resolved caller identity — never taken from untrusted body fields alone."""

    principal: str
    run_id: str | None
    role_id: str | None
    instance_id: str | None
    attempt_id: str | None
    generation: int | None
    session_ref: str | None
    workspace_id: str
    workspace_root: str
    context_kind: Literal["run", "admin"]


def resolve_tool_subject(
    *,
    principal: str,
    workspace_id: str,
    workspace_root: str,
    run_id: str | None = None,
    role_id: str | None = None,
    instance_id: str | None = None,
    attempt_id: str | None = None,
    generation: int | None = None,
    session_ref: str | None = None,
    context_kind: Literal["run", "admin"] = "run",
) -> ToolSubject:
    if not principal.strip():
        raise ValueError("Authenticated principal is required")
    if not workspace_id.strip():
        raise ValueError("workspaceId is required")
    if context_kind == "run" and not run_id:
        raise ValueError("run-scoped tool calls require runId")
    if context_kind == "admin" and run_id:
        raise ValueError("admin tool context cannot bind a runId")
    return ToolSubject(
        principal=principal.strip(),
        run_id=run_id,
        role_id=role_id,
        instance_id=instance_id,
        attempt_id=attempt_id,
        generation=generation,
        session_ref=session_ref,
        workspace_id=workspace_id,
        workspace_root=workspace_root,
        context_kind=context_kind,
    )


def build_tool_action_descriptor(
    *,
    subject: ToolSubject,
    params: ToolActionParams,
    scope: str,
) -> ActionDescriptor:
    """Build ActionDescriptor for mcp.tools.call — digest binds the concrete action."""
    return ActionDescriptor(
        operation_type="mcp.tools.call",
        params=params.model_dump(by_alias=True, mode="json"),
        workspace_id=subject.workspace_id,
        workspace_root=subject.workspace_root,
        scope=scope,
        environment_id=None,
        attempt_id=subject.attempt_id,
        generation=subject.generation,
        instance_id=subject.instance_id,
        session_ref=subject.session_ref,
    ).normalized()


def _now() -> datetime:
    return datetime.now(UTC)


def evaluate_platform_tool_action(
    *,
    descriptor: ActionDescriptor,
    authorization: PlatformActionAuthorizationRow | None,
    mode: Literal["preflight", "execute"] = "execute",
    at: datetime | None = None,
    allowed_operation_types: frozenset[str] | set[str] | None = None,
    required_authority: str = "platform_tool",
) -> EvaluationResult:
    """Judge a platform action against PlatformActionAuthorizationRow.

    Default allow-list is mcp.tools.call / authority platform_tool. Builtin
    callers pass registered builtin.* types and platform_builtin authority.
    There is no native_confirmed field and no path that sets native confirmation.
    Shared rules: digest, scope, expiry, revoke, reject, once-consume.
    """
    descriptor = descriptor.normalized()
    allowed = allowed_operation_types or frozenset({"mcp.tools.call"})
    if descriptor.operation_type not in allowed:
        return EvaluationResult(
            "deny",
            "invalid_operation",
            f"platform branch only authorizes {sorted(allowed)}",
        )
    if not descriptor.scope.strip():
        return EvaluationResult("deny", "missing_scope", "Action scope is required")
    if not descriptor.workspace_id.strip():
        return EvaluationResult("deny", "missing_workspace", "workspaceId is required")

    if authorization is None:
        if mode == "preflight":
            return EvaluationResult(
                "ask",
                "approval_required",
                "No platform authorization record; user decision required",
            )
        return EvaluationResult(
            "deny",
            "approval_required",
            "Execute refused without a platform authorization record",
        )

    if authorization.authority != required_authority:
        return EvaluationResult(
            "deny",
            "wrong_authority",
            f"Authorization authority is not {required_authority}",
        )

    when = at or _now()
    if authorization.revoked_at is not None:
        return EvaluationResult("deny", "grant_revoked", "Authorization was revoked")
    if authorization.expires_at <= when:
        return EvaluationResult("deny", "grant_expired", "Authorization expired")

    if authorization.status == "rejected" or authorization.user_decision == "reject":
        return EvaluationResult("deny", "user_rejected", "User rejected the action")

    if authorization.status == "pending" or authorization.user_decision is None:
        return EvaluationResult(
            "ask",
            "awaiting_user",
            "Platform decision not yet recorded",
        )

    if authorization.status == "revoked":
        return EvaluationResult("deny", "grant_revoked", "Authorization was revoked")

    if authorization.status == "consumed":
        if not authorization.consumed_by_operation_id:
            return EvaluationResult("deny", "grant_consumed", "Once-grant already consumed")
        # Caller must still pass digest checks; allow candidate for same operation.
    elif authorization.status != "approved":
        return EvaluationResult(
            "defer",
            "indeterminate_status",
            f"Authorization status={authorization.status} is not executable",
        )

    if authorization.user_decision != "approve":
        return EvaluationResult("deny", "user_rejected", "User did not approve the action")

    live_digest = action_descriptor_digest(descriptor)
    if authorization.action_digest != live_digest:
        return EvaluationResult(
            "deny",
            "action_digest_mismatch",
            "Final action does not match approved ActionDescriptor",
        )

    if authorization.scope != descriptor.scope:
        return EvaluationResult(
            "deny",
            "scope_mismatch",
            "Grant scope does not match current action scope",
        )

    if (
        descriptor.attempt_id
        and authorization.attempt_id
        and authorization.attempt_id != descriptor.attempt_id
    ):
        return EvaluationResult(
            "deny",
            "attempt_mismatch",
            "Grant attemptId does not match current attempt",
        )
    if (
        descriptor.instance_id
        and authorization.instance_id
        and authorization.instance_id != descriptor.instance_id
    ):
        return EvaluationResult(
            "deny",
            "instance_mismatch",
            "Grant instanceId does not match current instance",
        )
    if descriptor.session_ref and authorization.session_ref:
        if authorization.session_ref != descriptor.session_ref:
            return EvaluationResult(
                "deny",
                "session_mismatch",
                "Grant sessionRef does not match current session",
            )

    return EvaluationResult("allow", "permitted", "Action permitted under platform_tool grant")


def decide_platform_action(
    row: PlatformActionAuthorizationRow,
    *,
    decision: PlatformDecision,
    expected_action_digest: str,
    decided_by: str,
    at: datetime | None = None,
) -> PlatformActionAuthorizationRow:
    when = at or _now()
    if row.authority not in {"platform_tool", "platform_builtin"}:
        raise ValueError("Only platform_tool/platform_builtin rows may be decided here")
    if row.status != "pending":
        raise ValueError(f"Cannot decide authorization in status={row.status}")
    if row.action_digest != expected_action_digest:
        raise ValueError("expectedActionDigest does not match authorization")
    if not decided_by.strip():
        raise ValueError("decided_by principal is required")
    row.user_decision = decision
    row.decided_by = decided_by.strip()
    row.decided_at = when
    row.updated_at = when
    if decision == "approve":
        row.status = "approved"
    else:
        row.status = "rejected"
    return row


def consume_platform_once(
    row: PlatformActionAuthorizationRow,
    *,
    operation_id: str,
    at: datetime | None = None,
) -> bool:
    """CAS-style once consume. Returns False if already consumed by another operation."""
    when = at or _now()
    if row.authority not in {"platform_tool", "platform_builtin"}:
        return False
    if row.status == "consumed":
        return row.consumed_by_operation_id == operation_id
    if row.status != "approved":
        return False
    if row.revoked_at is not None:
        return False
    if row.expires_at <= when:
        return False
    row.status = "consumed"
    row.consumed_by_operation_id = operation_id
    row.consumed_at = when
    row.updated_at = when
    return True


def authorization_meta_public(row: PlatformActionAuthorizationRow) -> dict[str, Any]:
    """Safe view — never includes secrets or native_confirmed fiction."""
    return {
        "authority": row.authority,
        "status": row.status,
        "actionDigest": row.action_digest,
        "grantVersion": row.grant_version,
        "consumedByOperationId": row.consumed_by_operation_id,
        "revokedAt": row.revoked_at.isoformat() if row.revoked_at else None,
    }
