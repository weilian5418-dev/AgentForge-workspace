"""Document location mapping for Markdown / PPTX text extracts (D14-09)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from agentforge.retrieval.offsets import build_offset_map

DocumentLocKind = Literal[
    "markdown_heading", "markdown_fence", "markdown_body", "pptx_shape", "pptx_notes"
]


@dataclass(frozen=True)
class DocumentLocation:
    kind: DocumentLocKind
    start_line: int | None
    end_line: int | None
    start_byte: int | None
    end_byte: int | None
    heading_id: str | None = None
    page_index: int | None = None
    slide_id: str | None = None
    shape_id: str | None = None
    evidence_visual: str = "not_run"  # never claim render pass from text extract
    extractor_version: str = "doc-loc-v1"


@dataclass(frozen=True)
class MarkdownSectionSlice:
    heading_id: str | None
    title: str | None
    level: int | None
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    kind: str  # heading | body | fence


def extract_markdown_section_slices(
    raw: bytes, *, source_path: str = "doc.md"
) -> tuple[list[MarkdownSectionSlice], str | None]:
    """Parse markdown into section/fence slices with original line/byte ranges."""
    try:
        from agentforge.document_artifacts.markdown_parser import parse_markdown_bytes
    except ImportError:
        return [], "markdown_parser_unavailable"

    parsed = parse_markdown_bytes(raw, source_path=source_path)
    if parsed.blocked:
        return [], parsed.blocked_code

    try:
        offsets = build_offset_map(raw)
    except (ValueError, UnicodeDecodeError):
        return [], "utf8_decode_failed"

    slices: list[MarkdownSectionSlice] = []
    for heading in parsed.headings:
        start_b, end_b = offsets.byte_range_for_lines(heading.line, heading.end_line)
        slices.append(
            MarkdownSectionSlice(
                heading_id=heading.section_id,
                title=heading.text,
                level=heading.level,
                start_line=heading.line,
                end_line=heading.end_line,
                start_byte=start_b,
                end_byte=end_b,
                kind="heading",
            )
        )
    for fence in parsed.code_fences:
        # Fence line is start; approximate single-line marker — end_line unknown → same line.
        start_b, end_b = offsets.byte_range_for_lines(fence.line, fence.line)
        slices.append(
            MarkdownSectionSlice(
                heading_id=None,
                title=fence.language or None,
                level=None,
                start_line=fence.line,
                end_line=fence.line,
                start_byte=start_b,
                end_byte=end_b,
                kind="fence",
            )
        )
    return slices, None


def map_document_location(
    *,
    media_hint: str,
    raw: bytes,
    line: int | None = None,
    page_index: int | None = None,
    shape_id: str | None = None,
    heading_id: str | None = None,
) -> DocumentLocation:
    """Map a logical document cursor to byte/line location without inventing visual evidence."""
    hint = media_hint.casefold()
    if "markdown" in hint or hint.endswith(".md") or hint == "text/markdown":
        slices, err = extract_markdown_section_slices(raw)
        if err:
            return DocumentLocation(
                kind="markdown_body",
                start_line=line,
                end_line=line,
                start_byte=None,
                end_byte=None,
                heading_id=heading_id,
                evidence_visual="unavailable",
            )
        if heading_id:
            for s in slices:
                if s.heading_id == heading_id:
                    return DocumentLocation(
                        kind="markdown_heading",
                        start_line=s.start_line,
                        end_line=s.end_line,
                        start_byte=s.start_byte,
                        end_byte=s.end_byte,
                        heading_id=s.heading_id,
                        evidence_visual="not_run",
                    )
        if line is not None:
            start_b: int | None
            end_b: int | None
            try:
                offsets = build_offset_map(raw)
                start_b, end_b = offsets.byte_range_for_lines(line, line)
            except (ValueError, UnicodeDecodeError):
                start_b = None
                end_b = None
            return DocumentLocation(
                kind="markdown_body",
                start_line=line,
                end_line=line,
                start_byte=start_b,
                end_byte=end_b,
                heading_id=heading_id,
                evidence_visual="not_run",
            )
        return DocumentLocation(
            kind="markdown_body",
            start_line=1,
            end_line=1,
            start_byte=0,
            end_byte=0,
            evidence_visual="not_run",
        )

    if "pptx" in hint or "presentation" in hint:
        slide_id = f"slide-{page_index}" if page_index else None
        return DocumentLocation(
            kind="pptx_notes" if shape_id == "notes" else "pptx_shape",
            start_line=None,
            end_line=None,
            start_byte=None,
            end_byte=None,
            page_index=page_index,
            slide_id=slide_id,
            shape_id=shape_id,
            evidence_visual="not_run",  # text extract ≠ visual pass
        )

    return DocumentLocation(
        kind="markdown_body",
        start_line=line,
        end_line=line,
        start_byte=None,
        end_byte=None,
        evidence_visual="unavailable",
    )


def pptx_locations_from_extract(raw: bytes) -> tuple[list[DocumentLocation], dict[str, Any]]:
    """Enumerate PPTX text locations after package gate. Does not create missing notes slides."""
    from agentforge.retrieval.extracts import extract_pptx_structured

    structured = extract_pptx_structured(raw)
    locs: list[DocumentLocation] = []
    for slide in structured.get("slides", []):
        page = int(slide["pageIndex"])
        slide_id = str(slide["slideId"])
        for shape in slide.get("shapes", []):
            locs.append(
                DocumentLocation(
                    kind="pptx_shape",
                    start_line=None,
                    end_line=None,
                    start_byte=None,
                    end_byte=None,
                    page_index=page,
                    slide_id=slide_id,
                    shape_id=str(shape.get("shapeId")),
                    evidence_visual="not_run",
                )
            )
        if slide.get("hasNotes"):
            locs.append(
                DocumentLocation(
                    kind="pptx_notes",
                    start_line=None,
                    end_line=None,
                    start_byte=None,
                    end_byte=None,
                    page_index=page,
                    slide_id=slide_id,
                    shape_id="notes",
                    evidence_visual="not_run",
                )
            )
    meta = {
        "quality": structured.get("quality"),
        "evidenceVisual": structured.get("evidence_visual", "not_run"),
        "reasonCode": structured.get("reason_code"),
    }
    return locs, meta
