"""Bounded Markdown parse → summary AST (D13-03)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token

MAX_MARKDOWN_BYTES = 1_048_576
MAX_MARKDOWN_TOKENS = 50_000
MAX_NESTING_DEPTH = 32
MAX_LINE_CHARS = 8_192
MAX_HEADINGS = 512
MAX_CODE_FENCE_CHARS = 200_000

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_OPEN_RE = re.compile(r"</?[A-Za-z][^>]*>")


@dataclass(frozen=True, slots=True)
class MarkdownHeading:
    level: int
    text: str
    normalized: str
    line: int  # 1-based
    end_line: int
    section_id: str


@dataclass(frozen=True, slots=True)
class MarkdownCodeFence:
    language: str
    line: int
    char_count: int


@dataclass(frozen=True, slots=True)
class MarkdownLinkRef:
    kind: str  # link | image
    href: str
    line: int


@dataclass
class ParsedMarkdown:
    source_path: str
    input_hash: str
    text_length: int
    token_count: int
    max_nesting: int
    headings: list[MarkdownHeading] = field(default_factory=list)
    code_fences: list[MarkdownCodeFence] = field(default_factory=list)
    links: list[MarkdownLinkRef] = field(default_factory=list)
    html_locations: list[tuple[int, str]] = field(default_factory=list)
    control_char_lines: list[int] = field(default_factory=list)
    overlong_lines: list[int] = field(default_factory=list)
    blocked_code: str | None = None
    blocked_message: str | None = None

    @property
    def blocked(self) -> bool:
        return self.blocked_code is not None


def normalize_heading_text(value: str) -> str:
    """Match key only; reports keep the original heading text."""
    collapsed = " ".join(unicodedata.normalize("NFKC", value).split())
    return collapsed.casefold()


def _line_of(token: Token) -> int:
    if token.map is None:
        return 1
    return int(token.map[0]) + 1


def _end_line_of(token: Token) -> int:
    if token.map is None:
        return _line_of(token)
    return int(token.map[1])


def _inline_text(token: Token) -> str:
    if not token.children:
        return token.content or ""
    parts: list[str] = []
    for child in token.children:
        if child.type == "text":
            parts.append(child.content)
        elif child.type == "code_inline":
            parts.append(child.content)
        elif child.children:
            parts.append(_inline_text(child))
    return "".join(parts)


def _collect_links(token: Token, line: int, out: list[MarkdownLinkRef]) -> None:
    if not token.children:
        return
    for child in token.children:
        if child.type in {"link_open", "image"}:
            href = str(child.attrGet("href") or child.attrGet("src") or "")
            out.append(
                MarkdownLinkRef(
                    kind="image" if child.type == "image" else "link",
                    href=href,
                    line=line,
                )
            )
        if child.children:
            _collect_links(child, line, out)


def _scan_source_anomalies(text: str) -> tuple[list[int], list[int]]:
    control_lines: list[int] = []
    overlong: list[int] = []
    for index, line in enumerate(text.splitlines(), start=1):
        if _CONTROL_RE.search(line):
            control_lines.append(index)
        if len(line) > MAX_LINE_CHARS:
            overlong.append(index)
    return control_lines, overlong


def _detect_html_locations(text: str) -> list[tuple[int, str]]:
    """Separate detection pass — html=false AST cannot prove absence of raw HTML."""
    md = MarkdownIt("commonmark", {"html": True})
    locations: list[tuple[int, str]] = []
    for token in md.parse(text):
        if token.type in {"html_block", "html_inline"}:
            snippet = (token.content or "").strip().replace("\n", " ")
            locations.append((_line_of(token), snippet[:120]))
        if token.type == "inline" and token.children:
            for child in token.children:
                if child.type == "html_inline":
                    snippet = (child.content or "").strip().replace("\n", " ")
                    locations.append((_line_of(token), snippet[:120]))
    if not locations:
        # Fallback for edge cases: obvious tags still present as text.
        for index, line in enumerate(text.splitlines(), start=1):
            match = _HTML_OPEN_RE.search(line)
            if match:
                locations.append((index, match.group(0)[:120]))
    return locations


def _max_nesting(tokens: list[Token]) -> int:
    depth = 0
    peak = 0
    for token in tokens:
        if token.nesting > 0:
            depth += 1
            peak = max(peak, depth)
        elif token.nesting < 0:
            depth = max(0, depth - 1)
    return peak


def parse_markdown_bytes(
    data: bytes,
    *,
    source_path: str,
    allow_raw_html: bool = False,
    max_bytes: int = MAX_MARKDOWN_BYTES,
) -> ParsedMarkdown:
    input_hash = hashlib.sha256(data).hexdigest()
    if len(data) > max_bytes:
        return ParsedMarkdown(
            source_path=source_path,
            input_hash=input_hash,
            text_length=len(data),
            token_count=0,
            max_nesting=0,
            blocked_code="markdown_byte_budget",
            blocked_message=f"Markdown exceeds {max_bytes} bytes",
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ParsedMarkdown(
            source_path=source_path,
            input_hash=input_hash,
            text_length=len(data),
            token_count=0,
            max_nesting=0,
            blocked_code="markdown_not_utf8",
            blocked_message="Markdown entry is not valid UTF-8",
        )

    control_lines, overlong = _scan_source_anomalies(text)
    md = MarkdownIt("commonmark", {"html": bool(allow_raw_html)})
    md.enable(["table", "strikethrough"])
    tokens = md.parse(text)
    if len(tokens) > MAX_MARKDOWN_TOKENS:
        return ParsedMarkdown(
            source_path=source_path,
            input_hash=input_hash,
            text_length=len(text),
            token_count=len(tokens),
            max_nesting=0,
            control_char_lines=control_lines,
            overlong_lines=overlong,
            blocked_code="markdown_token_budget",
            blocked_message=f"Markdown exceeds {MAX_MARKDOWN_TOKENS} tokens",
        )
    nesting = _max_nesting(tokens)
    if nesting > MAX_NESTING_DEPTH:
        return ParsedMarkdown(
            source_path=source_path,
            input_hash=input_hash,
            text_length=len(text),
            token_count=len(tokens),
            max_nesting=nesting,
            control_char_lines=control_lines,
            overlong_lines=overlong,
            blocked_code="markdown_nesting_budget",
            blocked_message=f"Markdown nesting exceeds {MAX_NESTING_DEPTH}",
        )

    headings: list[MarkdownHeading] = []
    fences: list[MarkdownCodeFence] = []
    links: list[MarkdownLinkRef] = []

    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.type == "heading_open":
            level = int(token.tag[1]) if len(token.tag) == 2 and token.tag[0] == "h" else 1
            title = ""
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                title = _inline_text(tokens[i + 1])
                _collect_links(tokens[i + 1], _line_of(token), links)
            normalized = normalize_heading_text(title)
            line = _line_of(token)
            headings.append(
                MarkdownHeading(
                    level=level,
                    text=title,
                    normalized=normalized,
                    line=line,
                    end_line=_end_line_of(token),
                    section_id=f"h{level}:L{line}:{normalized[:64]}",
                )
            )
        elif token.type == "fence":
            lang = (token.info or "").strip().split()[0] if token.info else ""
            content = token.content or ""
            fences.append(
                MarkdownCodeFence(
                    language=lang,
                    line=_line_of(token),
                    char_count=len(content),
                )
            )
        elif token.type == "inline":
            _collect_links(token, _line_of(token), links)
        i += 1

    if len(headings) > MAX_HEADINGS:
        return ParsedMarkdown(
            source_path=source_path,
            input_hash=input_hash,
            text_length=len(text),
            token_count=len(tokens),
            max_nesting=nesting,
            headings=headings[:MAX_HEADINGS],
            code_fences=fences,
            links=links,
            control_char_lines=control_lines,
            overlong_lines=overlong,
            blocked_code="markdown_heading_budget",
            blocked_message=f"Markdown exceeds {MAX_HEADINGS} headings",
        )

    for fence in fences:
        if fence.char_count > MAX_CODE_FENCE_CHARS:
            return ParsedMarkdown(
                source_path=source_path,
                input_hash=input_hash,
                text_length=len(text),
                token_count=len(tokens),
                max_nesting=nesting,
                headings=headings,
                code_fences=fences,
                links=links,
                control_char_lines=control_lines,
                overlong_lines=overlong,
                blocked_code="markdown_code_budget",
                blocked_message=f"Code fence at line {fence.line} exceeds budget",
            )

    html_locations = [] if allow_raw_html else _detect_html_locations(text)
    return ParsedMarkdown(
        source_path=source_path,
        input_hash=input_hash,
        text_length=len(text),
        token_count=len(tokens),
        max_nesting=nesting,
        headings=headings,
        code_fences=fences,
        links=links,
        html_locations=html_locations,
        control_char_lines=control_lines,
        overlong_lines=overlong,
    )


def section_body_character_count(
    text: str, heading: MarkdownHeading, next_heading: MarkdownHeading | None
) -> int:
    lines = text.splitlines()
    start = heading.line  # content starts on following line
    end = next_heading.line - 1 if next_heading is not None else len(lines)
    if start >= len(lines):
        return 0
    body = "\n".join(lines[start:end])
    return len(body.strip())
