"""Controlled SlideDeckSpec → PPTX generation and readback (D13-07)."""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any, Self

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt
from pydantic import Field, model_validator

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import ShortText
from agentforge.document_artifacts.pptx_checks import check_pptx_content, check_pptx_package
from agentforge.document_artifacts.pptx_package import inspect_pptx_package


class SlideTableSpec(ContractModel):
    rows: list[list[ShortText]] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def rectangular(self) -> Self:
        width = len(self.rows[0])
        if width < 1 or width > 16:
            raise ValueError("table width must be 1..16")
        if any(len(row) != width for row in self.rows):
            raise ValueError("table rows must share the same width")
        return self


class SlideSpec(ContractModel):
    title: ShortText
    bullets: list[ShortText] = Field(default_factory=list, max_length=32)
    notes: ShortText
    table: SlideTableSpec | None = None
    image_png: bytes | None = None


class SlideDeckSpec(ContractModel):
    title: ShortText
    slides: list[SlideSpec] = Field(min_length=1, max_length=50)
    font_name: ShortText = "Microsoft YaHei"
    margin_inches: float = Field(default=0.6, ge=0.2, le=2.0)


class GeneratedPptx(ContractModel):
    content_hash: str
    bytes_size: int
    slide_count: int
    source_mapping_hash: str
    semantic_hash: str


def _semantic_payload(spec: SlideDeckSpec) -> dict[str, Any]:
    return {
        "title": spec.title,
        "fontName": spec.font_name,
        "marginInches": spec.margin_inches,
        "slides": [
            {
                "title": slide.title,
                "bullets": list(slide.bullets),
                "notes": slide.notes,
                "table": None if slide.table is None else [list(r) for r in slide.table.rows],
                "hasImage": slide.image_png is not None,
                "imageSha256": (
                    None if slide.image_png is None else hashlib.sha256(slide.image_png).hexdigest()
                ),
            }
            for slide in spec.slides
        ],
    }


def semantic_hash(spec: SlideDeckSpec) -> str:
    raw = json.dumps(
        _semantic_payload(spec), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_pptx(spec: SlideDeckSpec) -> tuple[bytes, GeneratedPptx]:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    margin = Inches(spec.margin_inches)
    mapping: list[dict[str, Any]] = []

    for index, slide_spec in enumerate(spec.slides, start=1):
        slide = prs.slides.add_slide(blank)
        title_box = slide.shapes.add_textbox(
            margin, margin, prs.slide_width - 2 * margin, Inches(1.0)
        )
        title_frame = title_box.text_frame
        title_frame.clear()
        p = title_frame.paragraphs[0]
        p.text = slide_spec.title
        p.font.size = Pt(32)
        p.font.bold = True
        p.font.name = spec.font_name
        p.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)  # type: ignore[no-untyped-call]
        p.alignment = PP_ALIGN.LEFT

        body = slide.shapes.add_textbox(
            margin,
            Inches(1.6),
            Inches(7.5),
            Inches(4.5),
        )
        tf = body.text_frame
        tf.clear()
        tf.word_wrap = True
        for i, bullet in enumerate(slide_spec.bullets or [""]):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            para.text = bullet
            para.level = 0
            para.font.size = Pt(18)
            para.font.name = spec.font_name

        if slide_spec.table is not None:
            rows = len(slide_spec.table.rows)
            cols = len(slide_spec.table.rows[0])
            table_shape = slide.shapes.add_table(
                rows,
                cols,
                Inches(8.4),
                Inches(1.8),
                Inches(4.2),
                Inches(0.4 * rows + 0.2),
            ).table
            for r, row in enumerate(slide_spec.table.rows):
                for c, cell in enumerate(row):
                    table_shape.cell(r, c).text = cell

        if slide_spec.image_png is not None:
            slide.shapes.add_picture(
                io.BytesIO(slide_spec.image_png),
                Inches(8.4),
                Inches(4.2),
                width=Inches(4.0),
            )

        notes = slide.notes_slide
        notes.notes_text_frame.clear()
        notes.notes_text_frame.text = slide_spec.notes
        mapping.append(
            {
                "pageIndex": index,
                "title": slide_spec.title,
                "notesChars": len(slide_spec.notes),
                "bulletCount": len(slide_spec.bullets),
                "hasTable": slide_spec.table is not None,
                "hasImage": slide_spec.image_png is not None,
            }
        )

    buffer = io.BytesIO()
    prs.save(buffer)
    data = buffer.getvalue()
    content_hash = hashlib.sha256(data).hexdigest()
    source_mapping_hash = hashlib.sha256(
        json.dumps(mapping, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    meta = GeneratedPptx(
        content_hash=content_hash,
        bytes_size=len(data),
        slide_count=len(spec.slides),
        source_mapping_hash=source_mapping_hash,
        semantic_hash=semantic_hash(spec),
    )
    return data, meta


def readback_verify(data: bytes, spec: SlideDeckSpec) -> dict[str, Any]:
    package = inspect_pptx_package(data)
    from agentforge.contracts.documents import PptxContentConfig, PptxPackageConfig

    pkg = check_pptx_package(data, PptxPackageConfig())
    content = check_pptx_content(
        data,
        PptxContentConfig(
            min_slides=len(spec.slides),
            max_slides=len(spec.slides),
            require_titles=True,
            require_notes=True,
        ),
    )
    prs = Presentation(io.BytesIO(data))
    titles = []
    notes = []
    for slide in prs.slides:
        title = ""
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            title = slide.shapes.title.text_frame.text.strip()
        else:
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    title = shape.text_frame.text.strip()
                    break
        titles.append(title)
        note = ""
        if slide.has_notes_slide:
            note = slide.notes_slide.notes_text_frame.text.strip()
        notes.append(note)
    return {
        "packageStatus": package.status,
        "packageCheck": pkg.status,
        "contentCheck": content.status,
        "titles": titles,
        "notes": notes,
        "expectedTitles": [s.title for s in spec.slides],
        "titlesMatch": titles == [s.title for s in spec.slides],
        "notesMatch": notes == [s.notes for s in spec.slides],
        "semanticHash": semantic_hash(spec),
    }
