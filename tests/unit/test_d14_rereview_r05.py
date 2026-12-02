"""Regression for rereview R05: render report gate + layout review_required."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image

from agentforge.artifacts.store import ArtifactStore
from agentforge.artifacts.validators import default_registry
from agentforge.contracts.documents import PptxLayoutConfig
from agentforge.contracts.plans import PlanningContext
from agentforge.document_artifacts.layout import check_render_layout
from agentforge.document_artifacts.persistence import (
    persist_render_operation,
    persist_render_report,
)
from agentforge.document_artifacts.render_profiles import (
    HostRendererProbe,
    default_renderer_profile,
)
from agentforge.document_artifacts.renderer import RenderOperation, RenderPageImage, RenderReport
from agentforge.planning.proposals import _artifact_for_kind


def _png_bytes(*, color: tuple[int, int, int], size: tuple[int, int] = (200, 200)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_pptx_default_plan_requires_render_and_layout() -> None:
    artifact = _artifact_for_kind("pptx", 0)
    ids = {v["id"] for v in artifact["validators"]}
    assert {"pptx_package", "pptx_content", "pptx_render", "pptx_layout"} <= ids
    for vid in ("pptx_render", "pptx_layout"):
        row = next(v for v in artifact["validators"] if v["id"] == vid)
        assert row["required"] is True
    criteria = {c["id"] for c in artifact["criteria"]}
    assert {"pptx.render", "pptx.layout"} <= criteria


def test_pptx_render_available_without_report_is_not_run(tmp_path: Path, monkeypatch) -> None:
    store = ArtifactStore(tmp_path / "store")
    content_hash = store.put_bytes(b"pptx-placeholder")
    monkeypatch.setattr(
        "agentforge.document_artifacts.render_profiles.probe_host_renderer",
        lambda: HostRendererProbe(
            libreoffice_path="soffice",
            pdftoppm_path="pdftoppm",
            pdfinfo_path="pdfinfo",
            available=True,
            detail="host renderer tools present",
        ),
    )
    validator = default_registry().get("pptx_render", "1")
    outcome = validator.run(
        store=store,
        content_hash=content_hash,
        meta={
            "kind": "pptx",
            "config": {
                "schemaVersion": "1",
                "rendererProfileId": "renderer-linux-lo-poppler-v1",
            },
        },
    )
    assert outcome.status == "not_run"
    assert "request_and_render" in (outcome.message or "")


def test_pptx_render_binds_persisted_report(tmp_path: Path, monkeypatch) -> None:
    store = ArtifactStore(tmp_path / "store")
    content = b"pptx-bytes-for-hash"
    content_hash = store.put_bytes(content)
    page_hash = store.put_bytes(_png_bytes(color=(40, 80, 120)))
    report = RenderReport(
        operation_id="rdr_test001",
        status="succeeded",
        source_hash=content_hash,
        bundle_hash=None,
        render_profile_hash="b" * 64,
        pdf_hash="c" * 64,
        page_set_hash="d" * 64,
        pages=[RenderPageImage(page_index=1, image_hash=page_hash, width=200, height=200)],
        message="ok",
    )
    monkeypatch.setattr(
        "agentforge.document_artifacts.render_profiles.probe_host_renderer",
        lambda: HostRendererProbe(
            libreoffice_path="soffice",
            pdftoppm_path="pdftoppm",
            pdfinfo_path="pdfinfo",
            available=True,
            detail="host renderer tools present",
        ),
    )
    validator = default_registry().get("pptx_render", "1")
    outcome = validator.run(
        store=store,
        content_hash=content_hash,
        meta={
            "kind": "pptx",
            "config": {
                "schemaVersion": "1",
                "rendererProfileId": "renderer-linux-lo-poppler-v1",
            },
            "renderReport": report,
        },
    )
    assert outcome.status == "passed"
    assert any(r.startswith("pageSet:") for r in outcome.evidence_refs)


def test_layout_review_required_is_not_run(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "store")
    # Nearly black → review_required severity, must not pass the formal gate.
    page_hash = store.put_bytes(_png_bytes(color=(0, 0, 0)))
    report = RenderReport(
        operation_id="rdr_layout1",
        status="succeeded",
        source_hash="e" * 64,
        bundle_hash=None,
        render_profile_hash="f" * 64,
        page_set_hash="aa" * 32,
        pages=[RenderPageImage(page_index=1, image_hash=page_hash, width=200, height=200)],
    )
    outcome = check_render_layout(
        report,
        store,
        PptxLayoutConfig(review_required_on_anomaly=True),
    )
    assert outcome.status == "not_run"
    assert any(f.severity == "review_required" for f in outcome.findings)

    layout_validator = default_registry().get("pptx_layout", "1")
    mapped = layout_validator.run(
        store=store,
        content_hash="e" * 64,
        meta={
            "kind": "pptx",
            "config": {
                "schemaVersion": "1",
                "reviewRequiredOnAnomaly": True,
            },
            "renderReport": report,
        },
    )
    assert mapped.status == "not_run"


def test_persist_render_operation_and_report(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "store")
    page_hash = store.put_bytes(_png_bytes(color=(10, 20, 30)))
    profile = default_renderer_profile()
    op = RenderOperation(
        operation_id="rdr_persist1",
        candidate_id="cand_1",
        source_hash="11" * 32,
        bundle_hash=None,
        request_hash="22" * 32,
        profile=profile,
        status="accepted",
        claim_token="claim_token",
        output_dir=tmp_path / "render_out",
    )
    report = RenderReport(
        operation_id=op.operation_id,
        status="succeeded",
        source_hash=op.source_hash,
        bundle_hash=None,
        render_profile_hash="33" * 32,
        pdf_hash="44" * 32,
        page_set_hash="55" * 32,
        pages=[RenderPageImage(page_index=1, image_hash=page_hash, width=200, height=200)],
        message="rendered",
    )
    added: list[object] = []
    session = MagicMock()
    session.add.side_effect = lambda row: added.append(row)
    session.get.return_value = SimpleNamespace(
        status="accepted", result_ref=None, error_code=None, updated_at=None
    )

    persist_render_operation(session, run_id="run_1", operation=op)
    persist_render_report(session, store, operation=op, report=report)

    assert len(added) == 2
    op_row, report_row = added
    assert op_row.id == op.operation_id
    assert op_row.kind == "render"
    assert op_row.validator_id == "pptx_render"
    assert report_row.operation_id == op.operation_id
    assert report_row.page_set_hash == report.page_set_hash
    assert report_row.output_manifest_ref
    assert session.get.return_value.status == "succeeded"


def test_rules_draft_pptx_includes_render_gate() -> None:
    from datetime import UTC, datetime

    run = SimpleNamespace(
        id="run_x",
        goal="deck",
        mode="auto",
        outputs=["pptx"],
        project_id="prj_1",
    )
    context = PlanningContext.model_validate(
        {
            "contextId": "ctx_1",
            "projectId": "prj_1",
            "runId": "run_x",
            "baselineId": "bl_1",
            "inputIds": [],
            "summary": "pptx draft",
            "contentHash": "aa" * 32,
            "createdAt": datetime.now(UTC).isoformat(),
        }
    )
    from agentforge.planning.proposals import build_rules_draft

    draft = build_rules_draft(run=run, context=context)
    validators = draft.work_packages[0].deliverables[0].validators
    ids = {v.id for v in validators}
    assert "pptx_render" in ids
    assert "pptx_layout" in ids
