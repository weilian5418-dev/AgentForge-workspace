"""Public tooling orchestration used by API/CLI."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.tools import (
    McpCatalogActivateRequest,
    McpCatalogSnapshotView,
    McpOperationView,
    McpServerConfigCreateRequest,
    McpServerListResponse,
    McpServerSummary,
    McpToolDecisionRequest,
    McpToolDefinitionView,
    McpToolPrepareRequest,
)
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import (
    McpCatalogSnapshotRow,
    McpOperationRow,
    McpResultRow,
    McpServerConfigRow,
    McpServerRow,
)
from agentforge.tooling.catalog import CatalogError, activate_bindings
from agentforge.tooling.dispatch import DispatchError, decide_and_enqueue, enqueue_probe
from agentforge.tooling.prepare import PrepareError, prepare_tool_call
from agentforge.tooling.recovery import (
    CancelResult,
    ReconcileResult,
    RecoveryError,
    reconcile_unknown_call,
    request_cancel,
)
from agentforge.tooling.registry import RegistryError, register_server_config
from agentforge.tooling.results import ResultError, authorize_result_read, build_operation_view
from agentforge.tooling.transports.stdio import stdio_support_matrix


class ToolingServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ToolingService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def register(
        self, principal: AuthenticatedPrincipal, request: McpServerConfigCreateRequest
    ) -> McpServerSummary:
        try:
            return register_server_config(
                self.session,
                request=request,
                owner_principal=principal.actor_ref,
                created_by=principal.actor_ref,
            )
        except RegistryError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc

    def list_servers(self, *, limit: int = 20, cursor: str | None = None) -> McpServerListResponse:
        limit = max(1, min(limit, 100))
        query = select(McpServerRow).order_by(
            McpServerRow.updated_at.desc(), McpServerRow.id.desc()
        )
        if cursor:
            query = query.where(McpServerRow.id < cursor)
        rows = list(self.session.scalars(query.limit(limit + 1)).all())
        items: list[McpServerSummary] = []
        for row in rows[:limit]:
            cfg = self.session.scalars(
                select(McpServerConfigRow).where(
                    McpServerConfigRow.server_id == row.id,
                    McpServerConfigRow.config_version == row.config_version,
                )
            ).first()
            items.append(
                McpServerSummary(
                    server_id=row.id,
                    display_name=row.display_name,
                    transport=(cfg.transport if cfg else "streamable_http"),  # type: ignore[arg-type]
                    status=row.status,  # type: ignore[arg-type]
                    config_version=row.config_version,
                    config_hash=cfg.config_hash if cfg else ("0" * 64),
                    catalog_status=row.catalog_status,  # type: ignore[arg-type]
                    supported_protocols=list(cfg.expected_protocols_json or []) if cfg else [],
                )
            )
        next_cursor = rows[limit].id if len(rows) > limit else None
        return McpServerListResponse(items=items, next_cursor=next_cursor)

    def request_probe(
        self,
        principal: AuthenticatedPrincipal,
        *,
        server_id: str,
        expected_config_version: int,
    ) -> McpOperationView:
        try:
            op = enqueue_probe(
                self.session,
                server_id=server_id,
                expected_config_version=expected_config_version,
                created_by=principal.actor_ref,
            )
        except DispatchError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc
        return self._op_view(op, None)

    def get_catalog(self, *, server_id: str, snapshot_id: str) -> McpCatalogSnapshotView:
        snap = self.session.get(McpCatalogSnapshotRow, snapshot_id)
        if snap is None or snap.server_id != server_id:
            raise ToolingServiceError("snapshot_not_found", "Catalog snapshot not found")
        tools = [
            McpToolDefinitionView(
                original_name=str(d.get("originalName")),
                display_name=str(d.get("displayName") or d.get("originalName")),
                description=d.get("description"),
                definition_hash=str(d.get("definitionHash")),
                annotations=dict(d.get("annotations") or {}),
                has_output_schema=d.get("outputSchema") is not None,
            )
            for d in (snap.definitions_json or [])
            if isinstance(d, dict)
        ]
        return McpCatalogSnapshotView(
            snapshot_id=snap.id,
            server_id=snap.server_id,
            config_version=snap.config_version,
            catalog_hash=snap.catalog_hash,
            protocol_version=snap.protocol_version,  # type: ignore[arg-type]
            status=snap.status,  # type: ignore[arg-type]
            tools=tools,
            created_at=snap.created_at,
        )

    def activate(
        self,
        principal: AuthenticatedPrincipal,
        *,
        server_id: str,
        snapshot_id: str,
        request: McpCatalogActivateRequest,
    ) -> list[str]:
        try:
            rows = activate_bindings(
                self.session,
                server_id=server_id,
                snapshot_id=snapshot_id,
                expected_catalog_hash=request.expected_catalog_hash,
                tools=[t.model_dump(by_alias=False) for t in request.tools],
                activated_by=principal.actor_ref,
                now=datetime.now(UTC),
            )
        except CatalogError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc
        return [r.id for r in rows]

    def prepare(
        self,
        principal: AuthenticatedPrincipal,
        request: McpToolPrepareRequest,
        *,
        workspace_id: str,
        workspace_root: str,
    ) -> McpOperationView:
        try:
            prepared = prepare_tool_call(
                self.session,
                principal=principal.actor_ref,
                request=request,
                workspace_id=workspace_id,
                workspace_root=workspace_root,
                network_policy_hash="",
                price_policy_hash=hashlib.sha256(b"verified_free_v1").hexdigest(),
                max_result_bytes=2 * 1024 * 1024,
            )
        except PrepareError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc
        op = self.session.get(McpOperationRow, prepared.operation_id)
        assert op is not None
        return self._op_view(op, None)

    def decide(
        self,
        principal: AuthenticatedPrincipal,
        *,
        operation_id: str,
        request: McpToolDecisionRequest,
    ) -> McpOperationView:
        try:
            op = decide_and_enqueue(
                self.session,
                operation_id=operation_id,
                decision=request.decision,
                expected_action_digest=request.expected_action_digest,
                expected_status_version=request.expected_status_version,
                decided_by=principal.actor_ref,
            )
        except DispatchError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc
        return self._op_view(op, None)

    def get_operation(
        self, principal: AuthenticatedPrincipal, operation_id: str
    ) -> McpOperationView:
        try:
            op, result = authorize_result_read(
                self.session, principal=principal.actor_ref, operation_id=operation_id
            )
        except ResultError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc
        return self._op_view(op, result)

    def cancel(
        self,
        principal: AuthenticatedPrincipal,
        *,
        operation_id: str,
        reason: str | None = None,
    ) -> CancelResult:
        try:
            return request_cancel(
                self.session,
                operation_id=operation_id,
                actor=principal.actor_ref,
                reason=reason,
            )
        except RecoveryError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc

    def reconcile(
        self,
        principal: AuthenticatedPrincipal,
        *,
        operation_id: str,
        note: str | None = None,
    ) -> ReconcileResult:
        try:
            return reconcile_unknown_call(
                self.session,
                operation_id=operation_id,
                actor=principal.actor_ref,
                note=note,
            )
        except RecoveryError as exc:
            raise ToolingServiceError(exc.code, exc.message) from exc

    @staticmethod
    def transport_capabilities() -> dict[str, object]:
        return {
            "streamable_http": {"status": "supported"},
            "stdio": stdio_support_matrix(),
            "oauth": {"status": "unsupported", "detail": "AUTH_FLOW_UNSUPPORTED"},
        }

    def _op_view(self, op: McpOperationRow, result: McpResultRow | None) -> McpOperationView:
        view = build_operation_view(op, result)
        return McpOperationView(
            operation_id=view["operationId"],
            kind=view["kind"],
            status=view["status"],
            status_version=view["statusVersion"],
            server_id=view["serverId"],
            tool_binding_id=view["toolBindingId"],
            action_digest=view["actionDigest"],
            effect_class=view["effectClass"],
            run_id=view["runId"],
            error_code=view["errorCode"],
            result_available=view["resultAvailable"],
        )
