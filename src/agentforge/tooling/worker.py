"""Control-plane worker for mcp.operation.v1 intents."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.engine import Engine

from agentforge.core.config import Settings
from agentforge.storage.uow import unit_of_work_connection
from agentforge.tooling.catalog import CatalogError, save_probe_catalog
from agentforge.tooling.connector import CallResult, ConnectorError, ProbeResult, run_connector_job
from agentforge.tooling.dispatch import DispatchError, arm_dispatch
from agentforge.tooling.repository import ToolingRepository
from agentforge.tooling.results import validate_result_envelope
from agentforge.tooling.transports.http import assert_http_endpoint_allowed


class WorkerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _signing_key(settings: Settings) -> str:
    if settings.internal_signing_key is None:
        raise WorkerError(
            "signing_key_missing",
            "AGENTFORGE_INTERNAL_SIGNING_KEY is required for MCP dispatch tickets",
        )
    return settings.internal_signing_key.get_secret_value()


def run_mcp_operation_from_settings(
    engine: Engine,
    settings: Settings,
    *,
    payload: dict[str, Any],
) -> str:
    operation_id = str(payload.get("operationId") or "")
    task_version = int(payload.get("taskVersion") or 1)
    if task_version != 1:
        raise WorkerError("unsupported_task_version", "Unsupported MCP task version")
    if not operation_id:
        raise WorkerError("operation_missing", "payload.operationId required")

    key = _signing_key(settings)
    # Phase 1: claim + arm + ticket (short txn)
    with unit_of_work_connection(engine) as uow:
        try:
            token, meta = arm_dispatch(uow.session, operation_id=operation_id, signing_key=key)
        except DispatchError as exc:
            raise WorkerError(exc.code, exc.message) from exc
        # Capture endpoint policy fields before leaving txn
        from sqlalchemy import select

        from agentforge.storage.models import McpServerConfigRow, McpServerRow

        server_id = meta.get("serverId")
        endpoint_url = None
        network_policy_ref = "np_unknown"
        allow_loopback = False
        expected_protocols: list[str] = ["2025-11-25"]
        network_class = "remote"
        if server_id:
            server = uow.session.get(McpServerRow, server_id)
            if server:
                cfg = uow.session.scalars(
                    select(McpServerConfigRow).where(
                        McpServerConfigRow.server_id == server_id,
                        McpServerConfigRow.config_version == server.config_version,
                    )
                ).first()
                if cfg and cfg.endpoint_json:
                    endpoint_url = str(cfg.endpoint_json.get("url") or "")
                    network_policy_ref = str(
                        cfg.endpoint_json.get("networkPolicyRef")
                        or cfg.network_policy_ref
                        or "np_unknown"
                    )
                    allow_loopback = bool(cfg.endpoint_json.get("allowLoopback") or False)
                    expected_protocols = list(cfg.expected_protocols_json or expected_protocols)
                    if allow_loopback:
                        network_class = "local"

        arguments = dict(meta.get("arguments") or {})
        kind = str(meta["kind"])
        attempt_id = str(meta["attemptId"])

    # Phase 2: network I/O outside transaction
    if endpoint_url:
        assert_http_endpoint_allowed(
            endpoint_url,
            network_policy_ref=network_policy_ref,
            network_class=network_class,
            allow_loopback=allow_loopback,
        )
    try:
        outcome = run_connector_job(
            ticket_token=token,
            signing_key=key,
            arguments=arguments if kind == "call" else None,
            expected_protocols=expected_protocols,
        )
    except ConnectorError as exc:
        with unit_of_work_connection(engine) as uow:
            repo = ToolingRepository(uow.session)
            op = repo.get_operation_for_update(operation_id)
            if op is not None:
                op.status = "failed"
                op.error_code = exc.code
                op.status_version += 1
                op.updated_at = datetime.now(UTC)
            repo.record_audit(
                action="probe" if kind == "probe" else "decide",
                actor="mcp_worker",
                now=datetime.now(UTC),
                server_id=str(server_id) if server_id else None,
                operation_id=operation_id,
                reason_code=exc.code,
                summary={"message": exc.message},
            )
        raise WorkerError(exc.code, exc.message) from exc

    # Phase 3: commit result
    with unit_of_work_connection(engine) as uow:
        repo = ToolingRepository(uow.session)
        now = datetime.now(UTC)
        if isinstance(outcome, ProbeResult):
            from agentforge.storage.models import McpServerRow

            server_row = uow.session.get(McpServerRow, server_id)
            if server_row is None:
                raise WorkerError("server_not_found", "Server missing at commit")
            try:
                snap = save_probe_catalog(
                    uow.session,
                    server_id=str(server_id),
                    config_version=server_row.config_version,
                    protocol_version=outcome.protocol_version,
                    definitions=outcome.definitions,
                    catalog_hash=outcome.catalog_hash,
                    probe_operation_id=operation_id,
                    now=now,
                )
            except CatalogError as exc:
                op = repo.get_operation_for_update(operation_id)
                if op:
                    op.status = "failed"
                    op.error_code = exc.code
                    op.status_version += 1
                    op.updated_at = now
                raise WorkerError(exc.code, exc.message) from exc
            repo.commit_result(
                operation_id=operation_id,
                attempt_id=attempt_id,
                validation_status="ok",
                effect_certainty="none",
                is_error=False,
                result_bytes_hash=outcome.catalog_hash,
                structured_hash=None,
                manifest_ref=snap.id,
                output_object_refs=[],
                provenance={"kind": "probe", "protocolVersion": outcome.protocol_version},
                now=now,
                terminal_status="succeeded",
            )
            return "succeeded"

        if isinstance(outcome, CallResult):
            envelope = validate_result_envelope(
                operation_id=operation_id,
                attempt_id=attempt_id,
                is_error=outcome.is_error,
                structured=outcome.structured,
                output_schema=None,
                result_bytes_hash=outcome.result_bytes_hash,
                structured_hash=outcome.structured_hash,
                effect_certainty="unknown" if outcome.is_error else "confirmed",
            )
            terminal = (
                "failed" if outcome.is_error or envelope.validation_status != "ok" else "succeeded"
            )
            repo.commit_result(
                operation_id=operation_id,
                attempt_id=attempt_id,
                validation_status=envelope.validation_status,
                effect_certainty=envelope.effect_certainty,
                is_error=outcome.is_error,
                result_bytes_hash=outcome.result_bytes_hash,
                structured_hash=outcome.structured_hash,
                manifest_ref=None,
                output_object_refs=[],
                provenance={"kind": "call", "textParts": len(outcome.text_parts)},
                now=now,
                terminal_status=terminal,
            )
            return terminal
        raise WorkerError("unknown_outcome", "Connector returned unexpected outcome type")
