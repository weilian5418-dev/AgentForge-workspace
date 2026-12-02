"""Typed short-transaction repository for builtin sessions (D17-02)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentforge.builtin.contracts import BuiltinInboxReceipt, BuiltinSessionView, BuiltinStepView
from agentforge.builtin.profiles import BUILTIN_ENGINE_LANGCHAIN, framework_fingerprint
from agentforge.storage.models import (
    BuiltinEventRow,
    BuiltinExecutorProfileRow,
    BuiltinInboxRow,
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
)


class BuiltinRepositoryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BuiltinRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert_profile_row(
        self,
        *,
        profile_id: str,
        config_version: int,
        config_hash: str,
        engine: str = BUILTIN_ENGINE_LANGCHAIN,
        toolset_version: str,
        execution_environment: str,
        limits_json: dict[str, Any] | None = None,
        features_json: dict[str, Any] | None = None,
        delegation_json: dict[str, Any] | None = None,
        policy_refs: list[str] | None = None,
        provider_profile_ref: str | None = None,
        enabled: bool = False,
        checkpoint_format_version: int = 1,
    ) -> BuiltinExecutorProfileRow:
        row = self.session.get(BuiltinExecutorProfileRow, profile_id)
        fingerprint = framework_fingerprint()
        if row is None:
            row = BuiltinExecutorProfileRow(
                id=profile_id,
                config_version=config_version,
                config_hash=config_hash,
                engine=engine,
                framework_fingerprint=fingerprint,
                provider_profile_ref=provider_profile_ref,
                toolset_version=toolset_version,
                execution_environment=execution_environment,
                limits_json=limits_json or {},
                features_json=features_json or {},
                delegation_json=delegation_json or {},
                policy_refs_json=policy_refs or [],
                checkpoint_format_version=checkpoint_format_version,
                enabled=enabled,
            )
            self.session.add(row)
        else:
            if row.config_version != config_version or row.config_hash != config_hash:
                row.config_version = config_version
                row.config_hash = config_hash
                row.engine = engine
                row.framework_fingerprint = fingerprint
                row.provider_profile_ref = provider_profile_ref
                row.toolset_version = toolset_version
                row.execution_environment = execution_environment
                row.limits_json = limits_json or {}
                row.features_json = features_json or {}
                row.delegation_json = delegation_json or {}
                row.policy_refs_json = policy_refs or []
                row.checkpoint_format_version = checkpoint_format_version
                row.enabled = enabled
        self.session.flush()
        return row

    def create_bound_session(
        self,
        *,
        instance_id: str,
        workspace_id: str,
        environment_id: str,
        profile_id: str,
        profile_config_version: int,
        operation_id: str,
        native_session_id: str | None = None,
        instance_attempt_id: str | None = None,
        run_id: str | None = None,
        plan_version: int | None = None,
        assignment_version: int | None = None,
        execution_generation: int = 1,
        toolset_version: str = "builtin-restricted-v1",
        engine: str = BUILTIN_ENGINE_LANGCHAIN,
    ) -> BuiltinSessionView:
        # Idempotent on create operation via session_ref derived from operation.
        session_ref = f"bsref_{operation_id}"
        existing = self.session.scalar(
            select(BuiltinSessionRow).where(BuiltinSessionRow.session_ref == session_ref)
        )
        if existing is not None:
            return self._session_view(existing)

        session_id = f"bsess_{uuid.uuid4().hex[:16]}"
        thread_namespace = (
            f"builtin:{session_id}:inst:{instance_id}:att:{instance_attempt_id or 'none'}"
            f":gen:{execution_generation}"
        )
        row = BuiltinSessionRow(
            id=session_id,
            session_ref=session_ref,
            native_session_id=native_session_id,
            instance_id=instance_id,
            workspace_id=workspace_id,
            environment_id=environment_id,
            profile_id=profile_id,
            profile_config_version=profile_config_version,
            run_id=run_id,
            plan_version=plan_version,
            assignment_version=assignment_version,
            instance_attempt_id=instance_attempt_id,
            execution_generation=execution_generation,
            thread_namespace=thread_namespace,
            worker_epoch=0,
            status="created",
            engine=engine,
            toolset_version=toolset_version,
            framework_fingerprint=framework_fingerprint(),
            checkpoint_format_version=1,
        )
        self.session.add(row)
        self.session.add(
            BuiltinSessionLeaseRow(
                session_id=session_id,
                owner=None,
                epoch=0,
                cas_version=1,
            )
        )
        self.session.flush()
        self.append_session_event(
            session_id=session_id,
            event_type="session.created",
            payload={"operationId": operation_id, "sessionRef": session_ref},
        )
        return self._session_view(row)

    def get_current_session(self, *, session_ref: str) -> BuiltinSessionView | None:
        row = self.session.scalar(
            select(BuiltinSessionRow).where(BuiltinSessionRow.session_ref == session_ref)
        )
        return self._session_view(row) if row is not None else None

    def get_session_by_id(self, session_id: str) -> BuiltinSessionRow | None:
        return self.session.get(BuiltinSessionRow, session_id)

    def insert_step_idempotently(
        self,
        *,
        session_id: str,
        logical_step_id: str,
        kind: str,
        request_hash: str,
        instance_attempt_id: str | None = None,
        graph_tool_call_id: str | None = None,
        status: str = "prepared",
    ) -> BuiltinStepView:
        existing = self.session.scalar(
            select(BuiltinStepRow).where(
                BuiltinStepRow.session_id == session_id,
                BuiltinStepRow.instance_attempt_id.is_(instance_attempt_id)
                if instance_attempt_id is None
                else BuiltinStepRow.instance_attempt_id == instance_attempt_id,
                BuiltinStepRow.logical_step_id == logical_step_id,
            )
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                raise BuiltinRepositoryError(
                    "STEP_IDEMPOTENCY_CONFLICT",
                    "logical step reused with a different request hash",
                )
            if graph_tool_call_id and existing.graph_tool_call_id not in {
                None,
                graph_tool_call_id,
            }:
                raise BuiltinRepositoryError(
                    "STEP_TOOL_CALL_CONFLICT",
                    "logical step reused with a different tool call id",
                )
            return self._step_view(existing)

        row = BuiltinStepRow(
            id=f"bstep_{uuid.uuid4().hex[:16]}",
            session_id=session_id,
            instance_attempt_id=instance_attempt_id,
            logical_step_id=logical_step_id,
            kind=kind,
            status=status,
            request_hash=request_hash,
            graph_tool_call_id=graph_tool_call_id,
        )
        self.session.add(row)
        self.session.flush()
        return self._step_view(row)

    def append_inbox_receipt(
        self,
        *,
        session_id: str,
        delivery_id: str,
        message_type: str,
        message_id: str | None = None,
        payload_ref: str | None = None,
    ) -> BuiltinInboxReceipt:
        existing = self.session.scalar(
            select(BuiltinInboxRow).where(BuiltinInboxRow.delivery_id == delivery_id)
        )
        if existing is not None:
            if existing.session_id != session_id:
                raise BuiltinRepositoryError(
                    "INBOX_SESSION_CONFLICT",
                    "delivery already bound to another builtin session",
                )
            return BuiltinInboxReceipt(
                inbox_id=existing.id,
                session_id=existing.session_id,
                delivery_id=existing.delivery_id,
                receipt_ref=existing.receipt_ref,
                message_type=existing.message_type,
                status=existing.status,  # type: ignore[arg-type]
            )

        receipt_ref = f"brecv_{uuid.uuid4().hex[:16]}"
        row = BuiltinInboxRow(
            id=f"binbox_{uuid.uuid4().hex[:16]}",
            session_id=session_id,
            delivery_id=delivery_id,
            message_id=message_id,
            message_type=message_type,
            payload_ref=payload_ref,
            receipt_ref=receipt_ref,
            status="received",
        )
        self.session.add(row)
        self.session.flush()
        self.append_session_event(
            session_id=session_id,
            event_type="inbox.received",
            payload={
                "deliveryId": delivery_id,
                "receiptRef": receipt_ref,
                "messageType": message_type,
            },
        )
        return BuiltinInboxReceipt(
            inbox_id=row.id,
            session_id=row.session_id,
            delivery_id=row.delivery_id,
            receipt_ref=row.receipt_ref,
            message_type=row.message_type,
            status="received",
        )

    def append_session_event(
        self,
        *,
        session_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> str:
        next_seq = (
            self.session.scalar(
                select(func.coalesce(func.max(BuiltinEventRow.sequence), 0)).where(
                    BuiltinEventRow.session_id == session_id
                )
            )
            or 0
        ) + 1
        event_id = f"bevt_{uuid.uuid4().hex[:16]}"
        self.session.add(
            BuiltinEventRow(
                id=event_id,
                session_id=session_id,
                sequence=next_seq,
                event_type=event_type,
                payload_json=payload or {},
            )
        )
        self.session.flush()
        return event_id

    def _session_view(self, row: BuiltinSessionRow) -> BuiltinSessionView:
        return BuiltinSessionView(
            session_id=row.id,
            session_ref=row.session_ref,
            instance_id=row.instance_id,
            workspace_id=row.workspace_id,
            environment_id=row.environment_id,
            profile_id=row.profile_id,
            profile_config_version=row.profile_config_version,
            instance_attempt_id=row.instance_attempt_id,
            execution_generation=row.execution_generation,
            worker_epoch=row.worker_epoch,
            status=row.status,  # type: ignore[arg-type]
            engine=row.engine,
            toolset_version=row.toolset_version,
            framework_fingerprint=row.framework_fingerprint,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _step_view(self, row: BuiltinStepRow) -> BuiltinStepView:
        return BuiltinStepView(
            step_id=row.id,
            session_id=row.session_id,
            logical_step_id=row.logical_step_id,
            kind=row.kind,  # type: ignore[arg-type]
            status=row.status,  # type: ignore[arg-type]
            request_hash=row.request_hash,
            model_call_id=row.model_call_id,
            tool_operation_ref=row.tool_operation_ref,
            graph_tool_call_id=row.graph_tool_call_id,
            error_code=row.error_code,
        )
