"""Authorize → outbox enqueue → claim → arm → ticket build."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
from agentforge.permissions.platform_actions import (
    consume_platform_once,
    decide_platform_action,
    evaluate_platform_tool_action,
)
from agentforge.queue.constants import INTENT_MCP_OPERATION
from agentforge.storage.models import (
    McpOperationRow,
    McpServerConfigRow,
    McpToolBindingRow,
    Outbox,
    PlatformActionAuthorizationRow,
)
from agentforge.tooling.budget import quote_tool_usage, reserve_for_subject
from agentforge.tooling.repository import ToolingRepository
from agentforge.tooling.tickets import DispatchTicket, sign_dispatch_ticket


class DispatchError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def decide_and_enqueue(
    session: Session,
    *,
    operation_id: str,
    decision: str,
    expected_action_digest: str,
    expected_status_version: int,
    decided_by: str,
    signing_key: str | None = None,
    budget_service: object | None = None,
    account_id: str | None = None,
) -> McpOperationRow:
    """Record approve/reject; on approve reserve (if needed) and write outbox same txn."""
    _ = signing_key  # ticket signed later at claim/arm time
    repo = ToolingRepository(session)
    op = repo.get_operation_for_update(operation_id)
    if op is None:
        raise DispatchError("operation_not_found", "Operation not found")
    if op.status_version != expected_status_version:
        raise DispatchError("status_version_conflict", "expectedStatusVersion mismatch")
    if op.status != "awaiting_decision":
        raise DispatchError("invalid_status", f"Cannot decide from status={op.status}")
    if not op.grant_id:
        raise DispatchError("grant_missing", "Operation has no platform grant")
    grant = session.get(PlatformActionAuthorizationRow, op.grant_id, with_for_update=True)
    if grant is None:
        raise DispatchError("grant_missing", "Platform authorization not found")

    decide_platform_action(
        grant,
        decision="approve" if decision == "approve" else "reject",
        expected_action_digest=expected_action_digest,
        decided_by=decided_by,
    )
    when = _now()
    if decision != "approve":
        op.status = "rejected"
        op.status_version += 1
        op.updated_at = when
        return op

    # Rebuild descriptor from stored action for evaluate (must match prepare digest).
    stored = dict(grant.action_json or {})
    params = dict(stored.get("params") or stored)
    workspace_root = str(stored.get("workspaceRoot") or "")
    operation_type = str(stored.get("operationType") or "mcp.tools.call")
    descriptor = ActionDescriptor(
        operation_type=operation_type,
        params=params,
        workspace_id=grant.workspace_id,
        workspace_root=workspace_root,
        scope=grant.scope,
        attempt_id=grant.attempt_id,
        instance_id=grant.instance_id,
        session_ref=grant.session_ref,
    ).normalized()
    if action_descriptor_digest(descriptor) != expected_action_digest:
        raise DispatchError("action_digest_mismatch", "expectedActionDigest mismatch")
    verdict = evaluate_platform_tool_action(
        descriptor=descriptor, authorization=grant, mode="execute"
    )
    if not verdict.permitted:
        raise DispatchError(verdict.code, verdict.detail)

    if not consume_platform_once(grant, operation_id=op.id, at=when):
        raise DispatchError("grant_consume_failed", "Failed to consume once-grant")

    reservation_id = None
    if op.kind == "call" and op.tool_binding_id:
        binding = session.get(McpToolBindingRow, op.tool_binding_id)
        if binding is None:
            raise DispatchError("tool_binding_inactive", "Tool binding missing")
        quote = quote_tool_usage(
            verified_free=bool(binding.verified_free),
            max_cost=binding.max_cost,
            currency=binding.currency,
        )
        reservation_id = reserve_for_subject(
            budget_service,
            account_id=account_id,
            subject_id=op.id,
            quote=quote,
        )
        op.budget_reservation_id = reservation_id

    op.status = "queued"
    op.status_version += 1
    op.updated_at = when
    session.add(
        Outbox(
            id=_id("obx"),
            run_id=op.run_id,
            event_id=None,
            intent_type=INTENT_MCP_OPERATION,
            target="mcp_connector",
            payload={
                "operationId": op.id,
                "taskVersion": 1,
            },
            idempotency_key=f"mcp.operation:{op.id}",
            delivery_status="pending",
            attempt_count=0,
            created_at=when,
            updated_at=when,
        )
    )
    return op


def enqueue_probe(
    session: Session,
    *,
    server_id: str,
    expected_config_version: int,
    created_by: str,
) -> McpOperationRow:
    from sqlalchemy import select

    from agentforge.storage.models import McpServerRow

    server = session.get(McpServerRow, server_id, with_for_update=True)
    if server is None:
        raise DispatchError("server_not_found", "MCP server not found")
    if server.config_version != expected_config_version:
        raise DispatchError("config_version_conflict", "expectedConfigVersion mismatch")
    cfg = session.scalars(
        select(McpServerConfigRow).where(
            McpServerConfigRow.server_id == server_id,
            McpServerConfigRow.config_version == expected_config_version,
        )
    ).first()
    if cfg is None:
        raise DispatchError("config_missing", "Server config not found")
    if cfg.transport != "streamable_http":
        raise DispatchError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            "Only streamable_http probe is available in this build",
        )
    when = _now()
    repo = ToolingRepository(session)
    request_hash = f"probe:{server_id}:{expected_config_version}"
    op = repo.insert_operation(
        kind="probe",
        created_by=created_by,
        idempotency_domain=f"server:{server_id}",
        idempotency_key=f"probe:{expected_config_version}:{when.strftime('%Y%m%d%H')}",
        request_hash=request_hash,
        now=when,
        server_id=server_id,
        status="queued",
    )
    # Hourly idempotency may collide — if same hash returned existing, ok; else conflict already raised
    if op.status != "queued":
        op.status = "queued"
        op.status_version += 1
        op.updated_at = when
    session.add(
        Outbox(
            id=_id("obx"),
            run_id=None,
            event_id=None,
            intent_type=INTENT_MCP_OPERATION,
            target="mcp_connector",
            payload={"operationId": op.id, "taskVersion": 1},
            idempotency_key=f"mcp.operation:{op.id}",
            delivery_status="pending",
            attempt_count=0,
            created_at=when,
            updated_at=when,
        )
    )
    repo.record_audit(
        action="probe",
        actor=created_by,
        now=when,
        server_id=server_id,
        operation_id=op.id,
    )
    return op


def build_dispatch_ticket(
    session: Session,
    *,
    operation: McpOperationRow,
    attempt_id: str,
    dispatch_id: str,
    signing_key: str,
    ttl_seconds: int = 120,
) -> str:
    cfg = None
    endpoint_url = None
    tool_name = None
    catalog_hash = None
    definition_hash = None
    if operation.server_id:
        from sqlalchemy import select

        from agentforge.storage.models import McpServerRow

        server = session.get(McpServerRow, operation.server_id)
        if server is None:
            raise DispatchError("server_not_found", "Server missing")
        cfg = session.scalars(
            select(McpServerConfigRow).where(
                McpServerConfigRow.server_id == operation.server_id,
                McpServerConfigRow.config_version == server.config_version,
            )
        ).first()
        if cfg is None:
            raise DispatchError("config_missing", "Config missing")
        if cfg.endpoint_json:
            endpoint_url = str(cfg.endpoint_json.get("url") or "")
    if operation.tool_binding_id:
        binding = session.get(McpToolBindingRow, operation.tool_binding_id)
        if binding:
            tool_name = binding.original_name
            definition_hash = binding.definition_hash
            from agentforge.storage.models import McpCatalogSnapshotRow

            snap = session.get(McpCatalogSnapshotRow, binding.snapshot_id)
            if snap:
                catalog_hash = snap.catalog_hash
    ticket = DispatchTicket(
        operation_id=operation.id,
        attempt_id=attempt_id,
        dispatch_id=dispatch_id,
        kind=operation.kind,
        server_id=operation.server_id or "unknown",
        config_version=cfg.config_version if cfg else 1,
        endpoint_url=endpoint_url,
        tool_name=tool_name,
        arguments_hash=operation.arguments_hash,
        catalog_hash=catalog_hash,
        definition_hash=definition_hash,
        expires_at_unix=int(time.time()) + ttl_seconds,
    )
    return sign_dispatch_ticket(ticket, signing_key=signing_key)


def arm_dispatch(
    session: Session,
    *,
    operation_id: str,
    signing_key: str,
) -> tuple[str, dict[str, Any]]:
    """Claim + arm inside short transactions boundary; returns ticket and call args."""
    repo = ToolingRepository(session)
    op = repo.get_operation_for_update(operation_id)
    if op is None:
        raise DispatchError("operation_not_found", "Operation not found")
    if op.status not in {"queued", "approved"}:
        raise DispatchError("invalid_status", f"Cannot claim status={op.status}")
    when = _now()
    attempt = repo.claim_operation_cas(
        operation_id=op.id,
        expected_status=op.status,
        expected_status_version=op.status_version,
        now=when,
    )
    if attempt is None:
        raise DispatchError("claim_conflict", "Operation claim lost race")
    dispatch_id = _id("mcpdisp")
    repo.record_dispatch_armed(attempt_id=attempt.id, dispatch_id=dispatch_id, now=when)
    # refresh op
    op = repo.get_operation_for_update(operation_id)
    assert op is not None
    token = build_dispatch_ticket(
        session,
        operation=op,
        attempt_id=attempt.id,
        dispatch_id=dispatch_id,
        signing_key=signing_key,
    )
    args = dict(op.arguments_json or {})
    meta = {
        "operationId": op.id,
        "attemptId": attempt.id,
        "dispatchId": dispatch_id,
        "kind": op.kind,
        "serverId": op.server_id,
        "arguments": args,
    }
    return token, meta
