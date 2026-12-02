"""PPTX package + content validators (D13-05/06)."""

from __future__ import annotations

import io
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from agentforge.contracts.documents import (
    PPTX_CONTENT,
    PPTX_PACKAGE,
    CriterionCoverage,
    DocumentCheckOutcome,
    DocumentFinding,
    DocumentLocation,
    PptxContentConfig,
    PptxPackageConfig,
)
from agentforge.document_artifacts.pptx_package import inspect_pptx_package


def _finding(
    *,
    code: str,
    severity: str,
    criterion_id: str,
    message: str,
    slide_id: str | None = None,
    page_index: int | None = None,
    shape_id: str | None = None,
) -> DocumentFinding:
    # Package-level findings still need a pptx location; use pageIndex=1 as deck root.
    return DocumentFinding(
        code=code,
        severity=severity,  # type: ignore[arg-type]
        criterion_id=criterion_id,
        location=DocumentLocation(
            kind="pptx",
            slide_id=slide_id or ("deck" if page_index is None else None),
            page_index=1 if page_index is None and slide_id is None else page_index,
            shape_id=shape_id,
        ),
        message=message,
    )


def check_pptx_package(data: bytes, config: PptxPackageConfig) -> DocumentCheckOutcome:
    _ = config
    report = inspect_pptx_package(data)
    findings = [
        _finding(
            code=item.code,
            severity="error",
            criterion_id="pptx.package",
            message=item.message if item.part is None else f"{item.message} ({item.part})",
        )
        for item in report.findings
    ]
    status = report.status
    if status == "blocked":
        mapped = "blocked"
    elif findings:
        mapped = "failed"
    else:
        mapped = "passed"
    return DocumentCheckOutcome(
        validator_id=PPTX_PACKAGE[0],
        validator_version=PPTX_PACKAGE[1],
        status=mapped,  # type: ignore[arg-type]
        findings=findings,
        coverage=[
            CriterionCoverage(
                criterion_id="pptx.package",
                status="failed" if mapped == "failed" else mapped,  # type: ignore[arg-type]
                finding_codes=sorted({f.code for f in findings}),
            )
        ],
        evidence_refs=[f"parts:{len(report.parts)}"],
        message=f"pptx package {mapped}",
    )


def _slide_title(slide: Any) -> str:
    if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
        return str(slide.shapes.title.text_frame.text).strip()
    for shape in slide.shapes:
        if shape.has_text_frame:
            text = str(shape.text_frame.text).strip()
            if text:
                return text
    return ""


def check_pptx_content(data: bytes, config: PptxContentConfig) -> DocumentCheckOutcome:
    package = inspect_pptx_package(data)
    if package.status != "passed":
        return DocumentCheckOutcome(
            validator_id=PPTX_CONTENT[0],
            validator_version=PPTX_CONTENT[1],
            status="blocked" if package.status == "blocked" else "failed",
            findings=[
                _finding(
                    code="pptx_package_not_clean",
                    severity="error",
                    criterion_id="pptx.content",
                    message="Package must pass pptx_package before content checks",
                )
            ],
            coverage=[
                CriterionCoverage(
                    criterion_id="pptx.content",
                    status="failed",
                    finding_codes=["pptx_package_not_clean"],
                )
            ],
            evidence_refs=[],
            message="content checks blocked by package failures",
        )

    findings: list[DocumentFinding] = []
    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        return DocumentCheckOutcome(
            validator_id=PPTX_CONTENT[0],
            validator_version=PPTX_CONTENT[1],
            status="failed",
            findings=[
                _finding(
                    code="pptx_unreadable",
                    severity="error",
                    criterion_id="pptx.content",
                    message=f"python-pptx could not open presentation: {type(exc).__name__}",
                )
            ],
            coverage=[
                CriterionCoverage(
                    criterion_id="pptx.content", status="failed", finding_codes=["pptx_unreadable"]
                )
            ],
            evidence_refs=[],
            message="pptx unreadable",
        )

    slide_count = len(prs.slides)
    if slide_count < config.min_slides or slide_count > config.max_slides:
        findings.append(
            _finding(
                code="pptx_slide_count",
                severity="error",
                criterion_id="pptx.content",
                message=(
                    f"Slide count {slide_count} outside [{config.min_slides}, {config.max_slides}]"
                ),
            )
        )

    for index, slide in enumerate(prs.slides, start=1):
        slide_id = f"slide-{index}"
        title = _slide_title(slide)
        if config.require_titles and not title:
            findings.append(
                _finding(
                    code="pptx_title_missing",
                    severity="error",
                    criterion_id="pptx.content",
                    message=f"Slide {index} is missing a title",
                    slide_id=slide_id,
                    page_index=index,
                )
            )
        has_notes = False
        try:
            has_notes = bool(
                slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip()
            )
        except Exception:  # noqa: BLE001
            has_notes = False
        if config.require_notes and not has_notes:
            findings.append(
                _finding(
                    code="pptx_notes_missing",
                    severity="error",
                    criterion_id="pptx.content",
                    message=f"Slide {index} is missing speaker notes",
                    slide_id=slide_id,
                    page_index=index,
                )
            )
        for shape in slide.shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                # Presence is enough; broken blips already fail package/media relations.
                continue
            if shape.has_table:
                table = shape.table
                if table.rows.__len__() < 1 or table.columns.__len__() < 1:
                    findings.append(
                        _finding(
                            code="pptx_empty_table",
                            severity="error",
                            criterion_id="pptx.content",
                            message=f"Slide {index} has an empty table",
                            slide_id=slide_id,
                            page_index=index,
                            shape_id=str(shape.shape_id),
                        )
                    )

    errors = [f for f in findings if f.severity == "error"]
    status = "failed" if errors else "passed"
    return DocumentCheckOutcome(
        validator_id=PPTX_CONTENT[0],
        validator_version=PPTX_CONTENT[1],
        status=status,  # type: ignore[arg-type]
        findings=findings,
        coverage=[
            CriterionCoverage(
                criterion_id="pptx.content",
                status=status,  # type: ignore[arg-type]
                finding_codes=sorted({f.code for f in findings}),
            )
        ],
        evidence_refs=[f"slides:{slide_count}"],
        message=f"pptx content {status}",
    )
