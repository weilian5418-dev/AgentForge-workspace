"""Text extraction profiles — UTF-8 primary; MD/PPTX text without visual claims (D14-05/09)."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from typing import Any

EXTRACTOR_VERSION = "extract-utf8-v1"
MARKDOWN_EXTRACTOR_VERSION = "markdown-sections-v1"
PPTX_EXTRACTOR_VERSION = "pptx-text-notes-v1"

_REGISTERED_ENCODINGS = frozenset({"utf-8", "utf8"})


@dataclass(frozen=True)
class TextExtract:
    text: str
    text_hash: str
    encoding: str
    extractor_version: str
    quality: str  # complete | partial | text_only | unavailable
    reason_code: str | None = None
    evidence_status: str = "not_verified"
    evidence_visual: str = "not_run"


def decode_text_profile(raw: bytes, *, encoding: str = "utf-8") -> TextExtract:
    enc = encoding.casefold()
    if enc not in _REGISTERED_ENCODINGS:
        return TextExtract(
            text="",
            text_hash=hashlib.sha256(b"").hexdigest(),
            encoding=encoding,
            extractor_version=EXTRACTOR_VERSION,
            quality="unavailable",
            reason_code="encoding_not_registered",
            evidence_status="unavailable",
            evidence_visual="unavailable",
        )
    try:
        text = raw.decode("utf-8")  # strict — no errors=replace
    except UnicodeDecodeError:
        return TextExtract(
            text="",
            text_hash=hashlib.sha256(b"").hexdigest(),
            encoding="utf-8",
            extractor_version=EXTRACTOR_VERSION,
            quality="unavailable",
            reason_code="utf8_decode_failed",
            evidence_status="unavailable",
            evidence_visual="unavailable",
        )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return TextExtract(
        text=text,
        text_hash=digest,
        encoding="utf-8",
        extractor_version=EXTRACTOR_VERSION,
        quality="complete",
        evidence_status="not_verified",
        evidence_visual="not_run",
    )


def extract_markdown_sections(raw: bytes, *, source_path: str = "doc.md") -> TextExtract:
    """Extract markdown text with section metadata available via locations module.

    Does not claim structure validation or visual review passed.
    """
    base = decode_text_profile(raw)
    if base.quality != "complete":
        return base

    try:
        from agentforge.document_artifacts.markdown_parser import parse_markdown_bytes
    except ImportError:
        return TextExtract(
            text=base.text,
            text_hash=base.text_hash,
            encoding=base.encoding,
            extractor_version=MARKDOWN_EXTRACTOR_VERSION,
            quality="text_only",
            reason_code="markdown_parser_unavailable",
            evidence_status="not_verified",
            evidence_visual="not_run",
        )

    parsed = parse_markdown_bytes(raw, source_path=source_path)
    if parsed.blocked:
        return TextExtract(
            text=base.text,
            text_hash=base.text_hash,
            encoding=base.encoding,
            extractor_version=MARKDOWN_EXTRACTOR_VERSION,
            quality="partial",
            reason_code=parsed.blocked_code,
            evidence_status="not_run",
            evidence_visual="not_run",
        )

    # Keep full text for indexing; headings/fences are locating aids only.
    return TextExtract(
        text=base.text,
        text_hash=base.text_hash,
        encoding=base.encoding,
        extractor_version=MARKDOWN_EXTRACTOR_VERSION,
        quality="text_only",
        reason_code=None,
        evidence_status="not_verified",
        evidence_visual="not_run",
    )


def extract_pptx_structured(raw: bytes) -> dict[str, Any]:
    """Return structured slide/shape/notes text. Never creates missing notes slides."""
    empty: dict[str, Any] = {
        "slides": [],
        "quality": "unavailable",
        "reason_code": None,
        "evidence_visual": "unavailable",
        "text": "",
        "text_hash": hashlib.sha256(b"").hexdigest(),
        "extractor_version": PPTX_EXTRACTOR_VERSION,
    }
    try:
        from pptx import Presentation

        from agentforge.document_artifacts.pptx_package import inspect_pptx_package
    except ImportError:
        empty["reason_code"] = "pptx_extractor_unavailable"
        return empty

    package = inspect_pptx_package(raw)
    if package.status != "passed":
        empty["reason_code"] = "pptx_package_not_clean"
        empty["evidence_visual"] = "not_run"
        empty["quality"] = "unavailable"
        return empty

    try:
        prs = Presentation(io.BytesIO(raw))
    except Exception:  # noqa: BLE001
        empty["reason_code"] = "pptx_extract_failed"
        empty["quality"] = "partial"
        empty["evidence_visual"] = "not_run"
        return empty

    slides_out: list[dict[str, Any]] = []
    parts: list[str] = []
    for index, slide in enumerate(prs.slides, start=1):
        slide_id = f"slide-{index}"
        shapes_out: list[dict[str, Any]] = []
        slide_bits: list[str] = [f"# {slide_id}"]
        for shape_index, shape in enumerate(slide.shapes, start=1):
            shape_id = f"shape-{shape_index}"
            if getattr(shape, "shape_id", None) is not None:
                shape_id = f"shape-{int(shape.shape_id)}"
            if getattr(shape, "has_text_frame", False):
                text = str(shape.text_frame.text).strip()
                if text:
                    shapes_out.append({"shapeId": shape_id, "text": text})
                    slide_bits.append(text)
        has_notes = bool(getattr(slide, "has_notes_slide", False))
        notes_text = ""
        if has_notes:
            notes_slide = slide.notes_slide
            if notes_slide is not None and notes_slide.notes_text_frame is not None:
                notes_text = str(notes_slide.notes_text_frame.text).strip()
                if notes_text:
                    slide_bits.append(f"[notes] {notes_text}")
        slides_out.append(
            {
                "pageIndex": index,
                "slideId": slide_id,
                "shapes": shapes_out,
                "hasNotes": has_notes and bool(notes_text),
                "notes": notes_text if notes_text else None,
            }
        )
        if len(slide_bits) > 1:
            parts.append("\n".join(slide_bits))

    text = "\n\n".join(parts)
    return {
        "slides": slides_out,
        "quality": "text_only",
        "reason_code": "visual_evidence_not_claimed",
        "evidence_visual": "not_run",
        "text": text,
        "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "extractor_version": PPTX_EXTRACTOR_VERSION,
        "pptxContentHash": hashlib.sha256(raw).hexdigest(),
    }


def extract_pptx_text_notes(raw: bytes) -> TextExtract:
    """Extract PPTX slide/notes text. Never marks visual/render evidence as verified."""
    structured = extract_pptx_structured(raw)
    return TextExtract(
        text=str(structured.get("text") or ""),
        text_hash=str(structured.get("text_hash") or hashlib.sha256(b"").hexdigest()),
        encoding="utf-8",
        extractor_version=PPTX_EXTRACTOR_VERSION,
        quality=str(structured.get("quality") or "unavailable"),
        reason_code=structured.get("reason_code"),
        evidence_status="not_verified"
        if structured.get("quality") == "text_only"
        else "unavailable",
        evidence_visual=str(structured.get("evidence_visual") or "not_run"),
    )
