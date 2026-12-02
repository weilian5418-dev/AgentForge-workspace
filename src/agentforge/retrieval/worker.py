"""Queue consumer for retrieval index / context intents (D14 / R03 / R08)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.retrieval import RetrievalActor
from agentforge.core.config import Settings
from agentforge.retrieval.indexer import (
    IndexerError,
    build_staging_from_descriptor,
    publish_index_generation,
)
from agentforge.retrieval.repository import RetrievalRepositoryError, claim_operation
from agentforge.retrieval.sources import FixedSourceDescriptor, default_source_registry
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import RetrievalOperationRow, RetrievalSourceRow
from agentforge.storage.uow import unit_of_work_connection


def _store(settings: Settings) -> ArtifactStore:
    return ArtifactStore(Path(settings.state_dir) / "artifact_store")


def _materialization_roots(settings: Settings) -> tuple[Path, Path]:
    root = Path(settings.state_dir) / "retrieval"
    return root / "staging", root / "generations"


def process_retrieval_index_build(
    engine: Any,
    settings: Settings,
    *,
    operation_id: str,
    claim_token: str | None = None,
) -> str:
    """Claim in a short transaction, build outside UOW, publish in a short transaction (R08)."""
    token = claim_token or f"claim_{uuid4().hex}"
    store = _store(settings)
    staging_root, generations_root = _materialization_roots(settings)

    # 1) Short claim transaction — commit before any file IO.
    with unit_of_work_connection(engine) as uow:
        op = uow.session.get(RetrievalOperationRow, operation_id)
        if op is None:
            raise RetrievalRepositoryError("operation_not_found", operation_id)
        source = uow.session.get(RetrievalSourceRow, op.source_id)
        if source is None:
            raise RetrievalRepositoryError("source_not_found", op.source_id)
        claim_operation(uow.session, operation_id=operation_id, claim_token=token)

        actor = RetrievalActor(
            actor_kind="worker",
            principal_id="worker_retrieval",
            project_id=source.project_id,
            run_id=f"run_index_{operation_id[:16]}",
        )
        registry = default_source_registry()
        try:
            descriptor = registry.resolve(
                uow.session,
                actor,
                kind=source.kind,  # type: ignore[arg-type]
                source_ref=source.source_ref,
                store=store,
            )
        except Exception:
            descriptor = FixedSourceDescriptor(
                source_kind=source.kind,  # type: ignore[arg-type]
                project_id=source.project_id,
                source_ref=source.source_ref,
                binding_hash=source.binding_hash,
                manifest_hash=source.manifest_hash,
                manifest_object_ref=source.manifest_object_ref,
                candidate_id=source.candidate_id,
                baseline_id=source.baseline_id,
                integration_version_id=source.integration_version_id,
                document_bundle_id=source.document_bundle_id,
                files=(),
            )
        source_id = source.id
        if not descriptor.files:
            op.status = "failed"
            op.error_code = "source_manifest_empty"
            return "failed"

    # 2) Build outside any UOW using claim-private staging.
    try:
        staging, _manifest = build_staging_from_descriptor(
            operation_id=operation_id,
            source_id=source_id,
            descriptor=descriptor,
            store=store,
            staging_root=staging_root,
            claim_token=token,
        )
    except Exception as exc:  # noqa: BLE001
        with unit_of_work_connection(engine) as uow:
            op = uow.session.get(RetrievalOperationRow, operation_id)
            if op is not None and op.claim_token == token:
                op.status = "failed"
                op.error_code = getattr(exc, "code", "build_failed")
        return "failed"

    # 3) Publish short transaction — re-check claim token.
    with unit_of_work_connection(engine) as uow:
        try:
            generation = publish_index_generation(
                uow.session,
                operation_id=operation_id,
                claim_token=token,
                staging=staging,
                generations_root=generations_root,
                expected_source_manifest_hash=descriptor.manifest_hash,
            )
        except (IndexerError, RetrievalRepositoryError) as exc:
            op = uow.session.get(RetrievalOperationRow, operation_id)
            if op is not None and op.claim_token == token:
                op.status = "failed"
                op.error_code = getattr(exc, "code", "publish_failed")
            staging.abandon()
            return "failed"
        return generation.status


def _mark_operation(
    session: Any,
    *,
    operation_id: str | None,
    status: str,
    error_code: str | None = None,
) -> None:
    if not operation_id:
        return
    op = session.get(RetrievalOperationRow, operation_id)
    if op is None:
        return
    op.status = status
    op.error_code = error_code


def process_context_pack_build(
    engine: Any,
    settings: Settings,
    *,
    payload: dict[str, Any],
) -> str:
    """Formal async pack path: authorized candidates + scopes → ContextPackRow.

    Payload must carry pre-authorized candidate texts (from a ledger-checked API
    enqueue) plus builder/recipient EffectiveReadScope dumps. Does not invent
    slice text from host paths.
    """
    from agentforge.contracts.retrieval import EffectiveReadScope, RetrievalActor
    from agentforge.retrieval.budgets import ContextBudget
    from agentforge.retrieval.contexts import PackCandidate, build_context_pack

    operation_id = str(payload.get("operationId") or "") or None
    run_id = str(payload.get("runId") or "")
    candidates_raw = payload.get("candidates") or []
    builder_scope_raw = payload.get("builderScope")
    recipient_raw = payload.get("recipient")
    recipient_scope_raw = payload.get("recipientScope")
    if not run_id or not candidates_raw or not builder_scope_raw or not recipient_raw:
        with unit_of_work_connection(engine) as uow:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code="pack_payload_incomplete",
            )
        return "failed_payload_incomplete"

    try:
        builder_scope = EffectiveReadScope.model_validate(builder_scope_raw)
        recipient = RetrievalActor.model_validate(recipient_raw)
        recipient_scope = (
            EffectiveReadScope.model_validate(recipient_scope_raw)
            if recipient_scope_raw
            else builder_scope
        )
        candidates = [
            PackCandidate(
                slice_ref=str(c["sliceRef"]),
                content_hash=str(c["contentHash"]),
                relative_path=str(c.get("relativePath") or ""),
                text=str(c["text"]),
                reason=str(c.get("reason") or "issued_slice"),
                priority=str(c.get("priority") or "normal"),
                source_snapshot_id=c.get("sourceSnapshotId"),
            )
            for c in candidates_raw
        ]
    except Exception as exc:  # noqa: BLE001
        with unit_of_work_connection(engine) as uow:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code=f"pack_payload_invalid:{type(exc).__name__}",
            )
        return "failed_payload_invalid"

    store = _store(settings)
    with unit_of_work_connection(engine) as uow:
        result = build_context_pack(
            builder_scope=builder_scope,
            recipient=recipient,
            recipient_scope=recipient_scope,
            run_id=run_id,
            candidates=candidates,
            objective=str(payload.get("objective") or ""),
            budget=ContextBudget(max_pack_bytes=int(payload.get("maxPackBytes") or 32768)),
            session=uow.session,
            store=store,
        )
        if result.pack is None:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code=result.reason_code or "pack_needs_input",
            )
            return f"needs_input:{result.reason_code or 'unknown'}"
        _mark_operation(uow.session, operation_id=operation_id, status="succeeded")
        return f"ready:{result.pack.pack_id}"


def process_context_summary_build(
    engine: Any,
    settings: Settings,
    *,
    payload: dict[str, Any],
) -> str:
    """Formal async summary path: load pack manifest → extractive SummaryCard row."""
    from datetime import UTC, datetime

    from agentforge.contracts.retrieval import ContextPack, ContextPackMember, RetrievalActor
    from agentforge.retrieval.slice_store import load_pack_manifest
    from agentforge.retrieval.summaries import SummaryError, build_extractive_summary
    from agentforge.storage.models import ContextPackRow, ContextSummaryRow

    operation_id = str(payload.get("operationId") or "") or None
    pack_id = str(payload.get("packId") or "")
    if not pack_id:
        with unit_of_work_connection(engine) as uow:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code="summary_missing_pack_id",
            )
        return "failed_missing_pack_id"

    store = _store(settings)
    with unit_of_work_connection(engine) as uow:
        row = uow.session.get(ContextPackRow, pack_id)
        if row is None:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code="pack_not_found",
            )
            return "failed_pack_not_found"
        if not row.manifest_object_ref:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code="pack_manifest_missing",
            )
            return "failed_manifest_missing"
        try:
            manifest = load_pack_manifest(store, row.manifest_object_ref)
        except Exception as exc:  # noqa: BLE001
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code=f"manifest_load_failed:{type(exc).__name__}",
            )
            return "failed_manifest_load"

        members_raw = list(manifest.get("members") or [])
        selected_texts: list[tuple[str, str, str]] = []
        pack_members: list[ContextPackMember] = []
        for m in members_raw:
            slice_ref = str(m.get("sliceRef") or "")
            content_hash = str(m.get("contentHash") or "")
            text = str(m.get("text") or "")
            reason = str(m.get("reason") or "member")
            if not slice_ref or not content_hash:
                continue
            pack_members.append(
                ContextPackMember(
                    slice_ref=slice_ref,
                    content_hash=content_hash,
                    reason=reason[:512],
                    bytes_budget=int(m.get("bytes") or len(text.encode("utf-8"))),
                )
            )
            if text:
                selected_texts.append((slice_ref, reason, text))

        recipient = RetrievalActor(
            actor_kind=row.recipient_kind,  # type: ignore[arg-type]
            principal_id=row.recipient_principal_id,
            project_id=row.project_id,
            run_id=row.run_id,
            instance_id=row.recipient_instance_id,
            session_id=row.recipient_session_id,
            attempt_id=row.recipient_attempt_id,
            assignment_version=row.recipient_assignment_version,
            execution_generation=row.recipient_execution_generation,
            grant_version=row.recipient_grant_version,
        )
        pack = ContextPack(
            pack_id=row.id,
            run_id=row.run_id,
            recipient_actor=recipient,
            source_versions_hash=row.source_versions_hash,
            policy_hash=row.policy_hash,
            pack_hash=row.pack_hash,
            members=pack_members,
            missing_reads=list(manifest.get("missingReads") or []),
            status=row.status,  # type: ignore[arg-type]
            created_at=row.created_at,
            expires_at=row.expires_at,
        )
        try:
            card = build_extractive_summary(
                pack,
                selected_texts=selected_texts,
                still_needed=list(manifest.get("missingReads") or []),
            )
        except SummaryError as exc:
            _mark_operation(
                uow.session,
                operation_id=operation_id,
                status="failed",
                error_code=exc.code,
            )
            return f"failed_summary:{exc.code}"

        summary_ref = None
        if store is not None:
            from agentforge.retrieval.slice_store import persist_pack_manifest

            summary_ref = persist_pack_manifest(
                store,
                card.model_dump(mode="json", by_alias=True),
            )
        uow.session.add(
            ContextSummaryRow(
                id=card.summary_id,
                pack_id=pack.pack_id,
                strategy=card.strategy,
                strategy_version=card.strategy_version,
                summary_ref=summary_ref,
                summary_hash=card.summary_hash,
                source_digest=card.source_digest,
                model_call_id=None,
                coverage_ref=None,
                status=card.status,
                created_at=datetime.now(UTC),
            )
        )
        _mark_operation(uow.session, operation_id=operation_id, status="succeeded")
        return f"ready:{card.summary_id}"


def process_retrieval_intent(
    engine: Any,
    settings: Settings,
    *,
    intent_type: str,
    payload: dict[str, Any],
) -> str:
    if intent_type in {"retrieval.index_build", "retrieval.rebuild"}:
        operation_id = str(payload.get("operationId") or "")
        if not operation_id:
            raise ValueError("retrieval index intent requires operationId")
        return process_retrieval_index_build(engine, settings, operation_id=operation_id)
    if intent_type == "context.invalidate":
        from agentforge.retrieval.invalidation import invalidate_dependents

        with unit_of_work_connection(engine) as uow:
            result = invalidate_dependents(
                uow.session,
                source_id=payload.get("sourceId"),
                generation_id=payload.get("generationId"),
                content_hash=payload.get("contentHash"),
                reason_code=str(payload.get("reasonCode") or "source_changed"),
            )
            return f"invalidated:{len(result.invalidated_ids)}"
    if intent_type == "context.pack_build":
        # Prefer formal candidate payload; legacy operation-only intents stay honest failures.
        if payload.get("candidates") and payload.get("builderScope") and payload.get("recipient"):
            return process_context_pack_build(engine, settings, payload=payload)
        operation_id = str(payload.get("operationId") or "")
        if not operation_id:
            return "unsupported_missing_operation"
        with unit_of_work_connection(engine) as uow:
            op = uow.session.get(RetrievalOperationRow, operation_id)
            if op is None:
                return "unsupported_operation_not_found"
            if op.status == "accepted":
                op.status = "failed"
                op.error_code = "pack_payload_incomplete"
            return "failed_payload_incomplete"
    if intent_type == "context.summary_build":
        if payload.get("packId"):
            return process_context_summary_build(engine, settings, payload=payload)
        operation_id = str(payload.get("operationId") or "")
        if not operation_id:
            return "unsupported_missing_operation"
        with unit_of_work_connection(engine) as uow:
            op = uow.session.get(RetrievalOperationRow, operation_id)
            if op is None:
                return "unsupported_operation_not_found"
            if op.status == "accepted":
                op.status = "failed"
                op.error_code = "summary_missing_pack_id"
            return "failed_missing_pack_id"
    raise ValueError(f"Unsupported retrieval intent: {intent_type}")


def run_retrieval_intent_from_settings(intent_type: str, payload: dict[str, Any]) -> str:
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise RuntimeError("Database is not configured")
    try:
        return process_retrieval_intent(engine, settings, intent_type=intent_type, payload=payload)
    finally:
        engine.dispose()
