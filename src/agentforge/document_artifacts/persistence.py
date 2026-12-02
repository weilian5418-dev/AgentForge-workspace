"""Persist document render operations and reports into the ledger (R05)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from agentforge.document_artifacts.renderer import RenderOperation, RenderReport


def persist_render_operation(
    session: Any,
    *,
    run_id: str,
    operation: RenderOperation,
    validator_id: str = "pptx_render",
    validator_version: str = "1",
    config_hash: str | None = None,
) -> Any:
    from agentforge.storage.models import DocumentOperationRow

    now = datetime.now(UTC)
    row = DocumentOperationRow(
        id=operation.operation_id,
        run_id=run_id,
        candidate_id=operation.candidate_id,
        bundle_id=None,
        kind="render",
        request_key=f"render:{operation.candidate_id}:{operation.request_hash}",
        request_hash=operation.request_hash,
        validator_id=validator_id,
        validator_version=validator_version,
        config_hash=config_hash,
        status=operation.status,
        claim_token=operation.claim_token,
        dispatch_started_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    return row


def persist_render_report(
    session: Any,
    store: Any,
    *,
    operation: RenderOperation,
    report: RenderReport,
) -> Any:
    from agentforge.storage.models import DocumentOperationRow, DocumentRenderReportRow

    manifest = {
        "operationId": report.operation_id,
        "status": report.status,
        "sourceHash": report.source_hash,
        "bundleHash": report.bundle_hash,
        "renderProfileHash": report.render_profile_hash,
        "pdfHash": report.pdf_hash,
        "pageSetHash": report.page_set_hash,
        "pages": [
            {
                "pageIndex": p.page_index,
                "imageHash": p.image_hash,
            }
            for p in report.pages
        ],
        "message": report.message,
        "errorCode": report.error_code,
    }
    manifest_ref = store.put_bytes(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    now = datetime.now(UTC)
    row = DocumentRenderReportRow(
        id=f"drr_{uuid4().hex[:16]}",
        operation_id=report.operation_id,
        source_hash=report.source_hash,
        bundle_hash=report.bundle_hash,
        render_profile_hash=report.render_profile_hash,
        pdf_ref=report.pdf_hash,
        page_set_hash=report.page_set_hash,
        output_manifest_ref=manifest_ref,
        status=report.status,
        message=report.message or "",
        created_at=now,
    )
    session.add(row)
    op = session.get(DocumentOperationRow, operation.operation_id)
    if op is not None:
        op.status = "succeeded" if report.status == "succeeded" else "failed"
        op.result_ref = row.id
        op.error_code = report.error_code
        op.updated_at = now
    return row
