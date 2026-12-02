"""Prepare a concrete MCP tools/call — validation only, no external I/O."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from agentforge.contracts.tools import McpToolPrepareRequest
from agentforge.permissions.platform_actions import resolve_tool_subject
from agentforge.storage.models import McpCatalogSnapshotRow, McpToolBindingRow, Run
from agentforge.tooling.authorization import (
    build_tool_input_manifest,
    input_manifest_hash,
    prepare_action_descriptor,
)
from agentforge.tooling.contracts import McpCallScope, ToolActionParams
from agentforge.tooling.repository import ToolingRepository
from agentforge.tooling.resources import ResourceError, resolve_resource_targets
from agentforge.tooling.schemas import SchemaBoundError, validate_arguments


class PrepareError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PreparedToolCall:
    operation_id: str
    grant_id: str
    action_digest: str
    status: str
    status_version: int


def prepare_tool_call(
    session: Session,
    *,
    principal: str,
    request: McpToolPrepareRequest,
    workspace_id: str,
    workspace_root: str,
    network_policy_hash: str,
    price_policy_hash: str,
    max_result_bytes: int,
    now: datetime | None = None,
    expires_in_seconds: int = 3600,
) -> PreparedToolCall:
    when = now or datetime.now(UTC)
    binding = session.get(McpToolBindingRow, request.tool_binding_id)
    if binding is None or not binding.active:
        raise PrepareError("tool_binding_inactive", "Tool binding not found or inactive")
    snap = session.get(McpCatalogSnapshotRow, binding.snapshot_id)
    if snap is None or snap.status != "active":
        raise PrepareError("catalog_stale", "Catalog snapshot is not active")
    run = session.get(Run, request.run_id)
    if run is None:
        raise PrepareError("run_not_found", "Run not found")
    if run.plan_version != request.expected_plan_version:
        raise PrepareError("plan_version_conflict", "expectedPlanVersion mismatch")

    definition = None
    for item in snap.definitions_json or []:
        if (
            isinstance(item, dict)
            and item.get("originalName") == binding.original_name
            and item.get("definitionHash") == binding.definition_hash
        ):
            definition = item
            break
    if definition is None:
        raise PrepareError("definition_missing", "Fixed tool definition not in snapshot")

    try:
        arguments = validate_arguments(
            dict(request.arguments),
            dict(definition.get("inputSchema") or {}),
        )
        resource_targets = resolve_resource_targets(arguments)
    except (SchemaBoundError, ResourceError) as exc:
        raise PrepareError(exc.code, exc.message) from exc

    manifest = build_tool_input_manifest(arguments=arguments, resource_targets=resource_targets)
    manifest_hash = input_manifest_hash(manifest)
    from sqlalchemy import select

    from agentforge.storage.models import McpServerConfigRow

    cfg = session.scalars(
        select(McpServerConfigRow).where(
            McpServerConfigRow.server_id == binding.server_id,
            McpServerConfigRow.config_version == snap.config_version,
        )
    ).first()
    if cfg is None:
        raise PrepareError("config_missing", "Server config version missing")

    params = ToolActionParams(
        server_id=binding.server_id,
        config_version=snap.config_version,
        catalog_hash=snap.catalog_hash,
        tool_binding_id=binding.id,
        original_name=binding.original_name,
        definition_hash=binding.definition_hash,
        arguments_hash=manifest.arguments_hash,
        input_manifest_hash=manifest_hash,
        effect_class=binding.effect_class,  # type: ignore[arg-type]
        grant_version=binding.grant_version,
        network_policy_hash=network_policy_hash or cfg.network_policy_hash,
        credential_version=cfg.credential_version,
        protocol_version=snap.protocol_version,  # type: ignore[arg-type]
        max_result_bytes=max_result_bytes,
        price_policy_hash=price_policy_hash,
    )
    call_scope = McpCallScope(
        server_id=binding.server_id,
        config_version=snap.config_version,
        catalog_hash=snap.catalog_hash,
        tool_binding_id=binding.id,
        definition_hash=binding.definition_hash,
        effect_class=binding.effect_class,  # type: ignore[arg-type]
        resource_fingerprint=hashlib_sha(
            "|".join(sorted(resource_targets)) if resource_targets else "none"
        ),
        network_policy_hash=params.network_policy_hash,
        credential_version=cfg.credential_version,
    )
    subject = resolve_tool_subject(
        principal=principal,
        workspace_id=workspace_id,
        workspace_root=workspace_root,
        run_id=request.run_id,
        attempt_id=request.attempt_id,
        context_kind="run",
    )
    descriptor, digest = prepare_action_descriptor(
        subject=subject, params=params, call_scope=call_scope
    )
    repo = ToolingRepository(session)
    grant = repo.insert_platform_authorization(
        requester_principal=principal,
        context_kind="run",
        workspace_id=workspace_id,
        action_digest=digest,
        scope=descriptor.scope,
        action_json={
            "params": params.model_dump(by_alias=True, mode="json"),
            "workspaceRoot": workspace_root,
            "operationType": "mcp.tools.call",
        },
        expires_at=when + timedelta(seconds=expires_in_seconds),
        now=when,
        run_id=request.run_id,
        attempt_id=request.attempt_id,
        grant_version=binding.grant_version,
    )
    request_hash = hashlib_sha(
        f"{request.run_id}:{binding.id}:{manifest.arguments_hash}:{request.expected_status_version}"
    )
    op = repo.insert_operation(
        kind="call",
        created_by=principal,
        idempotency_domain=f"run:{request.run_id}",
        idempotency_key=f"prepare:{binding.id}:{manifest.arguments_hash}",
        request_hash=request_hash,
        now=when,
        server_id=binding.server_id,
        tool_binding_id=binding.id,
        run_id=request.run_id,
        attempt_id=request.attempt_id,
        action_digest=digest,
        grant_id=grant.id,
        effect_class=binding.effect_class,
        arguments_hash=manifest.arguments_hash,
        arguments_json=arguments,
        input_manifest_json=manifest.model_dump(by_alias=True, mode="json"),
        status="awaiting_decision",
    )
    return PreparedToolCall(
        operation_id=op.id,
        grant_id=grant.id,
        action_digest=digest,
        status=op.status,
        status_version=op.status_version,
    )


def hashlib_sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
