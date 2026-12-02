"""Bounded layout heuristics over rendered page images (D13-09)."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

from PIL import Image, ImageStat

from agentforge.contracts.documents import (
    PPTX_LAYOUT,
    CriterionCoverage,
    DocumentCheckOutcome,
    DocumentFinding,
    DocumentLocation,
    PptxLayoutConfig,
)
from agentforge.document_artifacts.renderer import RenderPageImage, RenderReport

ALGORITHM_VERSION = "layout-heuristics-v1"


@dataclass(frozen=True, slots=True)
class LayoutThresholds:
    min_width: int = 100
    min_height: int = 100
    blank_mean_low: float = 3.0
    blank_mean_high: float = 252.0
    blank_stddev_max: float = 4.0


def _finding(
    code: str,
    message: str,
    *,
    page_index: int,
    severity: str = "error",
) -> DocumentFinding:
    return DocumentFinding(
        code=code,
        severity=severity,  # type: ignore[arg-type]
        criterion_id="pptx.layout",
        location=DocumentLocation(
            kind="pptx", page_index=page_index, slide_id=f"slide-{page_index}"
        ),
        message=message,
    )


def check_page_layout(
    image_bytes: bytes,
    *,
    page_index: int,
    thresholds: LayoutThresholds | None = None,
) -> list[DocumentFinding]:
    thr = thresholds or LayoutThresholds()
    findings: list[DocumentFinding] = []
    try:
        with Image.open(io.BytesIO(image_bytes)) as opened:
            rgb = opened.convert("RGB")
            width, height = rgb.size
            if width < thr.min_width or height < thr.min_height:
                findings.append(
                    _finding(
                        "pptx_page_too_small",
                        f"Page {page_index} image too small: {width}x{height}",
                        page_index=page_index,
                    )
                )
            stats = ImageStat.Stat(rgb)
            means = stats.mean
            stddevs = stats.stddev
            mean = sum(means) / 3.0
            stddev = sum(stddevs) / 3.0
            if mean <= thr.blank_mean_low and stddev <= thr.blank_stddev_max:
                findings.append(
                    _finding(
                        "pptx_page_nearly_black",
                        f"Page {page_index} appears nearly black",
                        page_index=page_index,
                        severity="review_required",
                    )
                )
            if mean >= thr.blank_mean_high and stddev <= thr.blank_stddev_max:
                findings.append(
                    _finding(
                        "pptx_page_blank",
                        f"Page {page_index} appears blank/white",
                        page_index=page_index,
                    )
                )
    except Exception as exc:  # noqa: BLE001
        findings.append(
            _finding(
                "pptx_page_decode_failed",
                f"Page {page_index} could not be decoded: {type(exc).__name__}",
                page_index=page_index,
            )
        )
    return findings


def check_render_layout(
    report: RenderReport,
    store: object,
    config: PptxLayoutConfig | None = None,
) -> DocumentCheckOutcome:
    cfg = config or PptxLayoutConfig()
    findings: list[DocumentFinding] = []
    if report.status != "succeeded" or not report.pages:
        return DocumentCheckOutcome(
            validator_id=PPTX_LAYOUT[0],
            validator_version=PPTX_LAYOUT[1],
            status="not_run" if report.status != "succeeded" else "failed",
            findings=[
                _finding(
                    "pptx_layout_no_pages",
                    "Layout check requires a succeeded render with pages",
                    page_index=1,
                    severity="error",
                )
            ],
            coverage=[
                CriterionCoverage(
                    criterion_id="pptx.layout",
                    status="not_run",
                    finding_codes=["pptx_layout_no_pages"],
                )
            ],
            evidence_refs=[f"render:{report.operation_id}"],
            message="layout not_run without pages",
        )

    for page in report.pages:
        raw = store.get_bytes(page.image_hash)  # type: ignore[attr-defined]
        findings.extend(check_page_layout(raw, page_index=page.page_index))

    errors = [f for f in findings if f.severity == "error"]
    reviews = [f for f in findings if f.severity == "review_required"]
    if errors:
        status = "failed"
    elif reviews and cfg.review_required_on_anomaly:
        # Must not pass — stage gate waits until visual review is recorded (R05).
        status = "not_run"
    else:
        status = "passed"

    page_set = (
        report.page_set_hash
        or hashlib.sha256("".join(p.image_hash for p in report.pages).encode()).hexdigest()
    )
    return DocumentCheckOutcome(
        validator_id=PPTX_LAYOUT[0],
        validator_version=PPTX_LAYOUT[1],
        status=status,  # type: ignore[arg-type]
        findings=findings,
        coverage=[
            CriterionCoverage(
                criterion_id="pptx.layout",
                status="failed" if errors else "passed",
                finding_codes=sorted({f.code for f in findings}),
            )
        ],
        evidence_refs=[
            f"render:{report.operation_id}",
            f"pageSet:{page_set}",
            f"algo:{cfg.algorithm_version}",
        ],
        message=f"layout {status}; review_required={len(reviews)}",
    )


def page_set_hash(pages: list[RenderPageImage]) -> str:
    payload = [{"pageIndex": p.page_index, "imageHash": p.image_hash} for p in pages]
    import json

    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
