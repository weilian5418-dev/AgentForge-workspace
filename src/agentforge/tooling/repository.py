"""Typed short-transaction access for MCP tooling tables."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agentforge.storage.models import (
    McpAttemptRow,
    McpAuditEventRow,
    McpCatalogSnapshotRow,
    McpOperationRow,
    McpResultRow,
    McpServerConfigRow,
    McpServerRow,
    McpToolBindingRow,
    PlatformActionAuthorizationRow,
)


class ToolingRepositoryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _config_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ToolingRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def insert_server_config(
        self,
        *,
        display_name: str,
        owner_principal: str,
        created_by: str,
        transport: str,
        endpoint_json: dict[str, Any] | None,
        stdio_json: dict[str, Any] | None,
        network_policy_ref: str | None,
        network_policy_hash: str,
        credential_ref: str | None,
        credential_version: int | None,
        expected_protocols: list[str],
        timeouts_json: dict[str, Any],
        now: datetime,
        enabled: bool = False,
    ) -> tuple[McpServerRow, McpServerConfigRow]:
        if transport == "streamable_http" and endpoint_json is None:
            raise ToolingRepositoryError("invalid_config", "streamable_http requires endpoint")
        if transport == "stdio" and stdio_json is None:
            raise ToolingRepositoryError("invalid_config", "stdio requires execution profile")
        server = McpServerRow(
            id=_id("mcpsrv"),
            display_name=display_name,
            owner_principal=owner_principal,
            status="enabled" if enabled else "draft",
            config_version=1,
            catalog_status=None,
            revision=1,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        hash_payload = {
            "credentialRef": credential_ref,
            "credentialVersion": credential_version,
            "endpoint": endpoint_json,
            "expectedProtocols": expected_protocols,
            "networkPolicyHash": network_policy_hash,
            "networkPolicyRef": network_policy_ref,
            "stdio": stdio_json,
            "timeouts": timeouts_json,
            "transport": transport,
        }
        # Omit inactive transport JSON so SQLAlchemy does not bind Jsonb(None)
        # (JSON null). The shape CHECK requires SQL NULL, not jsonb 'null'.
        config_kwargs: dict[str, Any] = {
            "id": _id("mcpcfg"),
            "server_id": server.id,
            "config_version": 1,
            "config_hash": _config_hash(hash_payload),
            "transport": transport,
            "network_policy_ref": network_policy_ref,
            "network_policy_hash": network_policy_hash,
            "credential_ref": credential_ref,
            "credential_version": credential_version,
            "expected_protocols_json": list(expected_protocols),
            "timeouts_json": dict(timeouts_json),
            "created_by": created_by,
            "created_at": now,
        }
        if endpoint_json is not None:
            config_kwargs["endpoint_json"] = endpoint_json
        if stdio_json is not None:
            config_kwargs["stdio_json"] = stdio_json
        config = McpServerConfigRow(**config_kwargs)
        self.session.add(server)
        self.session.flush()  # FK: configs.server_id → servers.id
        self.session.add(config)
        self.session.flush()
        return server, config

    def save_catalog_snapshot(
        self,
        *,
        server_id: str,
        config_version: int,
        catalog_hash: str,
        protocol_version: str,
        definitions: list[dict[str, Any]],
        probe_operation_id: str | None,
        now: datetime,
        status: str = "pending_review",
    ) -> McpCatalogSnapshotRow:
        # Reject cross-version references via FK; also verify config exists.
        cfg = self.session.scalars(
            select(McpServerConfigRow).where(
                McpServerConfigRow.server_id == server_id,
                McpServerConfigRow.config_version == config_version,
            )
        ).first()
        if cfg is None:
            raise ToolingRepositoryError(
                "config_version_missing",
                "Catalog snapshot requires an existing server config version",
            )
        row = McpCatalogSnapshotRow(
            id=_id("mcpcat"),
            server_id=server_id,
            config_version=config_version,
            catalog_hash=catalog_hash,
            protocol_version=protocol_version,
            status=status,
            definitions_json=list(definitions),
            definitions_object_ref=None,
            probe_operation_id=probe_operation_id,
            created_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def insert_operation(
        self,
        *,
        kind: str,
        created_by: str,
        idempotency_domain: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        server_id: str | None = None,
        tool_binding_id: str | None = None,
        run_id: str | None = None,
        instance_id: str | None = None,
        attempt_id: str | None = None,
        generation: int | None = None,
        action_digest: str | None = None,
        grant_id: str | None = None,
        effect_class: str | None = None,
        arguments_hash: str | None = None,
        arguments_json: dict[str, Any] | None = None,
        input_manifest_json: dict[str, Any] | None = None,
        status: str = "prepared",
    ) -> McpOperationRow:
        existing = self.session.scalars(
            select(McpOperationRow).where(
                McpOperationRow.idempotency_domain == idempotency_domain,
                McpOperationRow.idempotency_key == idempotency_key,
            )
        ).first()
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ToolingRepositoryError(
                    "idempotency_conflict",
                    "Idempotency key reused with a different request hash",
                )
            return existing
        row = McpOperationRow(
            id=_id("mcpop"),
            kind=kind,
            status=status,
            status_version=1,
            server_id=server_id,
            tool_binding_id=tool_binding_id,
            run_id=run_id,
            instance_id=instance_id,
            attempt_id=attempt_id,
            generation=generation,
            action_digest=action_digest,
            grant_id=grant_id,
            effect_class=effect_class,
            arguments_hash=arguments_hash,
            arguments_json=arguments_json,
            input_manifest_json=input_manifest_json,
            idempotency_domain=idempotency_domain,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_operation_for_update(self, operation_id: str) -> McpOperationRow | None:
        return self.session.get(
            McpOperationRow, operation_id, with_for_update=True, populate_existing=True
        )

    def claim_operation_cas(
        self,
        *,
        operation_id: str,
        expected_status: str,
        expected_status_version: int,
        now: datetime,
    ) -> McpAttemptRow | None:
        """Claim prepared/approved operation; rowcount 0 means do not execute."""
        result = self.session.execute(
            update(McpOperationRow)
            .where(
                McpOperationRow.id == operation_id,
                McpOperationRow.status == expected_status,
                McpOperationRow.status_version == expected_status_version,
            )
            .values(
                status="claimed",
                status_version=expected_status_version + 1,
                updated_at=now,
            )
        )
        if getattr(result, "rowcount", -1) != 1:
            return None
        attempt = McpAttemptRow(
            id=_id("mcpattempt"),
            operation_id=operation_id,
            attempt_no=1,
            claim_epoch=1,
            armed=False,
            effect_certainty="unknown",
            started_at=now,
            created_at=now,
        )
        self.session.add(attempt)
        self.session.flush()
        return attempt

    def record_dispatch_armed(
        self,
        *,
        attempt_id: str,
        dispatch_id: str,
        now: datetime,
    ) -> McpAttemptRow:
        attempt = self.session.get(
            McpAttemptRow, attempt_id, with_for_update=True, populate_existing=True
        )
        if attempt is None:
            raise ToolingRepositoryError("attempt_missing", "Attempt not found")
        if attempt.armed:
            if attempt.dispatch_id == dispatch_id:
                return attempt
            raise ToolingRepositoryError(
                "already_armed", "Attempt already armed with another dispatch"
            )
        attempt.armed = True
        attempt.dispatch_id = dispatch_id
        op = self.get_operation_for_update(attempt.operation_id)
        if op is None:
            raise ToolingRepositoryError("operation_missing", "Operation not found")
        op.status = "dispatch_armed"
        op.status_version += 1
        op.updated_at = now
        self.session.flush()
        return attempt

    def commit_result(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        validation_status: str,
        effect_certainty: str,
        is_error: bool,
        result_bytes_hash: str | None,
        structured_hash: str | None,
        manifest_ref: str | None,
        output_object_refs: list[str],
        provenance: dict[str, Any],
        now: datetime,
        terminal_status: str = "succeeded",
    ) -> McpResultRow:
        op = self.get_operation_for_update(operation_id)
        if op is None:
            raise ToolingRepositoryError("operation_missing", "Operation not found")
        attempt = self.session.get(
            McpAttemptRow, attempt_id, with_for_update=True, populate_existing=True
        )
        if attempt is None or attempt.operation_id != operation_id:
            raise ToolingRepositoryError("attempt_mismatch", "Attempt does not belong to operation")
        row = McpResultRow(
            id=_id("mcpres"),
            operation_id=operation_id,
            attempt_id=attempt_id,
            manifest_ref=manifest_ref,
            result_bytes_hash=result_bytes_hash,
            structured_hash=structured_hash,
            is_error=is_error,
            validation_status=validation_status,
            effect_certainty=effect_certainty,
            output_object_refs_json=list(output_object_refs),
            provenance_json=dict(provenance),
            created_at=now,
        )
        self.session.add(row)
        attempt.finished_at = now
        attempt.effect_certainty = effect_certainty
        op.result_id = row.id
        op.status = terminal_status
        op.status_version += 1
        op.updated_at = now
        self.session.flush()
        return row

    def insert_platform_authorization(
        self,
        *,
        requester_principal: str,
        context_kind: str,
        workspace_id: str,
        action_digest: str,
        scope: str,
        action_json: dict[str, Any],
        expires_at: datetime,
        now: datetime,
        run_id: str | None = None,
        role_id: str | None = None,
        instance_id: str | None = None,
        attempt_id: str | None = None,
        session_ref: str | None = None,
        grant_version: int = 1,
    ) -> PlatformActionAuthorizationRow:
        row = PlatformActionAuthorizationRow(
            id=_id("platauth"),
            authority="platform_tool",
            requester_principal=requester_principal,
            context_kind=context_kind,
            run_id=run_id,
            role_id=role_id,
            instance_id=instance_id,
            attempt_id=attempt_id,
            session_ref=session_ref,
            workspace_id=workspace_id,
            action_digest=action_digest,
            scope=scope,
            action_json=dict(action_json),
            grant_version=grant_version,
            status="pending",
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def activate_binding(
        self,
        *,
        server_id: str,
        snapshot_id: str,
        original_name: str,
        definition_hash: str,
        effect_class: str,
        activated_by: str,
        now: datetime,
        grant_version: int = 1,
        policy_version: int = 1,
        max_cost: str | None = None,
        currency: str | None = None,
        verified_free: bool = False,
    ) -> McpToolBindingRow:
        snap = self.session.get(McpCatalogSnapshotRow, snapshot_id)
        if snap is None or snap.server_id != server_id:
            raise ToolingRepositoryError(
                "snapshot_mismatch",
                "Tool binding snapshot does not belong to server",
            )
        row = McpToolBindingRow(
            id=_id("mcpbind"),
            server_id=server_id,
            snapshot_id=snapshot_id,
            original_name=original_name,
            definition_hash=definition_hash,
            effect_class=effect_class,
            grant_version=grant_version,
            policy_version=policy_version,
            max_cost=max_cost,
            currency=currency,
            verified_free=verified_free,
            active=True,
            activated_by=activated_by,
            created_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def record_audit(
        self,
        *,
        action: str,
        actor: str,
        now: datetime,
        server_id: str | None = None,
        operation_id: str | None = None,
        reason_code: str | None = None,
        request_id: str | None = None,
        summary: dict[str, Any] | None = None,
    ) -> McpAuditEventRow:
        row = McpAuditEventRow(
            id=_id("mcpaud"),
            action=action,
            actor=actor,
            request_id=request_id,
            server_id=server_id,
            operation_id=operation_id,
            reason_code=reason_code,
            summary_json=dict(summary or {}),
            created_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return row
