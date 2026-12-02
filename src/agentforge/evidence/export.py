"""Fixed evidence bundle export (D18-06)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.evidence import (
    MAX_EXPORT_BYTES,
    BodyPermission,
    EvidenceBundleManifest,
    EvidenceExportRequest,
    EvidenceExportView,
    EvidenceRef,
)
from agentforge.evidence.authorization import EvidenceAuthError, authorize_evidence_ref
from agentforge.evidence.resolver import resolve_failure
from agentforge.observability.redaction import sanitize_log_event
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import Run

# Process-local export registry until DB rows are always available.
_EXPORTS: dict[str, dict[str, Any]] = {}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare_evidence_export(
    session: Session,
    principal: AuthenticatedPrincipal,
    request: EvidenceExportRequest,
    *,
    state_dir: Path,
) -> EvidenceExportView:
    authorize_evidence_ref(
        session,
        principal,
        EvidenceRef(kind="run", id=request.run_id, run_id=request.run_id),
    )
    run = session.get(Run, request.run_id)
    if run is None:
        raise EvidenceAuthError("not_found", request.run_id)

    body_permission: BodyPermission = (
        "authorized_bodies" if request.include_bodies else "metadata_only"
    )
    if request.include_bodies and "deny_evidence_bodies" in principal.scopes:
        body_permission = "denied"
        request = EvidenceExportRequest.model_validate(
            {
                "runId": request.run_id,
                "includeBodies": False,
                "redactionPolicyVersion": request.redaction_policy_version,
                "reason": request.reason,
                "idempotencyKey": request.idempotency_key,
            }
        )

    if request.idempotency_key:
        for existing in _EXPORTS.values():
            if existing.get("idempotencyKey") == request.idempotency_key:
                return EvidenceExportView.model_validate(existing["view"])

    export_id = "eex_" + uuid.uuid4().hex
    view = EvidenceExportView(export_id=export_id, status="pending")
    _EXPORTS[export_id] = {
        "idempotencyKey": request.idempotency_key,
        "view": view.model_dump(mode="json", by_alias=True),
        "principal": principal.actor_ref,
        "runId": request.run_id,
    }
    return persist_evidence_bundle(
        session,
        principal,
        export_id=export_id,
        run_id=request.run_id,
        project_id=run.project_id,
        body_permission=body_permission,
        redaction_policy_version=request.redaction_policy_version,
        state_dir=state_dir,
    )


def persist_evidence_bundle(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    export_id: str,
    run_id: str,
    project_id: str,
    body_permission: BodyPermission,
    redaction_policy_version: str,
    state_dir: Path,
) -> EvidenceExportView:
    failure = resolve_failure(
        session,
        principal,
        operation_or_event_ref=EvidenceRef(kind="run", id=run_id, run_id=run_id),
    )
    payload = failure.model_dump(mode="json", by_alias=True)
    # Metadata-only by default — strip any accidental body fields.
    if body_permission != "authorized_bodies":
        for node in payload.get("nodes", []):
            summary = node.get("summary") or {}
            for banned in ("body", "prompt", "stderr", "content"):
                summary.pop(banned, None)
            node["summary"] = summary

    sanitized = sanitize_log_event({"evidence": payload, "eventCode": "evidence.export"})
    bundle_body = {
        "exportId": export_id,
        "evidence": sanitized.get("evidence", payload),
        "bodyPermission": body_permission,
        "redactionPolicyVersion": redaction_policy_version,
    }
    raw = json.dumps(bundle_body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    data = raw.encode("utf-8")
    if len(data) > MAX_EXPORT_BYTES:
        view = EvidenceExportView(
            export_id=export_id,
            status="failed",
            error="export exceeds max bytes",
        )
        _EXPORTS[export_id]["view"] = view.model_dump(mode="json", by_alias=True)
        return view

    manifest_hash = _sha256_bytes(data)
    out_dir = Path(state_dir).resolve() / "evidence_exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{export_id}.json"
    # Write object first, then publish view — no DB ref to missing file.
    tmp = out_path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(out_path)

    file_identity = {
        "path": str(out_path.name),
        "bytes": len(data),
        "sha256": manifest_hash,
    }
    bundle = EvidenceBundleManifest(
        bundle_id="eb_" + export_id.removeprefix("eex_"),
        run_id=run_id,
        project_id=project_id,
        manifest_hash=manifest_hash,
        object_refs=[file_identity],
        watermarks=failure.watermarks,
        gaps=failure.gaps,
        projection_version=failure.projection_version,
        redaction_policy_version=redaction_policy_version,
        body_permission=body_permission,
        generated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        generator="evidence.export.v1",
        complete=len(failure.gaps) == 0,
        missing_object_count=0,
    )
    # Persist optional DB row when migrated.
    from agentforge.storage import models as storage_models

    row_cls = getattr(storage_models, "EvidenceBundleRow", None)
    if row_cls is not None:
        session.add(
            row_cls(
                id=bundle.bundle_id,
                export_id=export_id,
                run_id=run_id,
                project_id=project_id,
                manifest_hash=manifest_hash,
                payload_ref=out_path.name,
                projection_version=bundle.projection_version,
                redaction_policy_version=redaction_policy_version,
                body_permission=body_permission,
                complete=bundle.complete,
                gaps_json=[g.model_dump(mode="json", by_alias=True) for g in failure.gaps],
                watermarks_json=[
                    w.model_dump(mode="json", by_alias=True) for w in failure.watermarks
                ],
                status="ready",
                created_by=principal.actor_ref,
            )
        )
        session.flush()

    view = EvidenceExportView(
        export_id=export_id,
        status="ready",
        bundle=bundle,
        download_ref=export_id,
    )
    _EXPORTS[export_id] = {
        **_EXPORTS.get(export_id, {}),
        "view": view.model_dump(mode="json", by_alias=True),
        "path": str(out_path),
        "sha256": manifest_hash,
        "principal": principal.actor_ref,
        "runId": run_id,
    }
    return view


def download_authorized_bundle(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    export_id: str,
    state_dir: Path,
) -> tuple[EvidenceExportView, bytes]:
    from sqlalchemy import select

    from agentforge.storage import models as storage_models

    stored = _EXPORTS.get(export_id)
    expected_hash: str | None = None
    view: EvidenceExportView | None = None
    if stored is None:
        row_cls = getattr(storage_models, "EvidenceBundleRow", None)
        if row_cls is None:
            raise EvidenceAuthError("not_found", export_id)
        row = session.scalar(select(row_cls).where(row_cls.export_id == export_id))
        if row is None:
            raise EvidenceAuthError("not_found", export_id)
        authorize_evidence_ref(
            session,
            principal,
            EvidenceRef(kind="run", id=row.run_id, run_id=row.run_id),
        )
        path = Path(state_dir).resolve() / "evidence_exports" / row.payload_ref
        expected_hash = row.manifest_hash
        view = EvidenceExportView(
            export_id=export_id,
            status=row.status,
            download_ref=export_id,
            bundle=EvidenceBundleManifest(
                bundle_id=row.id,
                run_id=row.run_id,
                project_id=row.project_id,
                manifest_hash=row.manifest_hash,
                object_refs=[{"path": row.payload_ref}],
                watermarks=[],
                gaps=[],
                projection_version=row.projection_version,
                redaction_policy_version=row.redaction_policy_version,
                body_permission=row.body_permission,
                generated_at=row.created_at.isoformat().replace("+00:00", "Z"),
                generator="evidence.export.v1",
                complete=row.complete,
            ),
        )
    else:
        authorize_evidence_ref(
            session,
            principal,
            EvidenceRef(kind="run", id=stored["runId"], run_id=stored["runId"]),
        )
        if "deny_all" in principal.scopes:
            raise EvidenceAuthError("forbidden", "export revoked for principal")
        path = Path(stored["path"])
        expected_hash = stored.get("sha256")
        view = EvidenceExportView.model_validate(stored["view"])

    if not path.is_file():
        raise EvidenceAuthError("not_found", "bundle object missing")
    root = Path(state_dir).resolve() / "evidence_exports"
    try:
        path.resolve().relative_to(root)
    except ValueError as exc:
        raise EvidenceAuthError("forbidden", "bundle path escape") from exc
    if path.is_symlink():
        raise EvidenceAuthError("forbidden", "symlink bundle rejected")

    data = path.read_bytes()
    digest = _sha256_bytes(data)
    if expected_hash and expected_hash != digest:
        raise EvidenceAuthError("integrity_error", "bundle hash mismatch")
    assert view is not None
    return view, data
