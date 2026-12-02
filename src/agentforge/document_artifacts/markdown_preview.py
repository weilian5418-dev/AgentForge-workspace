"""Safe Markdown preview derivative (never replaces the candidate)."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass

from agentforge.document_artifacts.markdown_parser import parse_markdown_bytes

_ALLOWED_SCHEMES = ("http://", "https://", "#")
_SCRIPT_RE = re.compile(r"(?is)<\s*(script|iframe|object|embed|link|meta)\b")


@dataclass(frozen=True, slots=True)
class MarkdownPreview:
    source_hash: str
    sanitizer_version: str
    html: str
    html_hash: str


SANITIZER_VERSION = "md-preview-v1"


def _safe_href(href: str, *, allow_external: bool) -> str | None:
    value = href.strip()
    if not value:
        return None
    lowered = value.casefold()
    if lowered.startswith(("javascript:", "file:", "data:", "vbscript:")):
        return None
    if value.startswith("#"):
        return html.escape(value, quote=True)
    if lowered.startswith(("http://", "https://")):
        return html.escape(value, quote=True) if allow_external else None
    # Bundle-relative paths become text-only placeholders in preview.
    return None


def render_safe_preview(
    data: bytes,
    *,
    source_path: str = "document.md",
    allow_external_links: bool = False,
) -> MarkdownPreview:
    parsed = parse_markdown_bytes(data, source_path=source_path, allow_raw_html=False)
    if parsed.blocked:
        body = f"<p>Preview blocked: {html.escape(parsed.blocked_message or parsed.blocked_code or '')}</p>"
    else:
        text = data.decode("utf-8")
        # Extremely small deterministic renderer: escape whole doc then restore headings/code lightly.
        # Not a full CommonMark HTML emitter — preview is evidence, not authority.
        escaped = html.escape(text)
        parts: list[str] = ["<article>"]
        for heading in parsed.headings:
            parts.append(
                f'<h{heading.level} id="{html.escape(heading.section_id, quote=True)}">'
                f"{html.escape(heading.text)}</h{heading.level}>"
            )
        for link in parsed.links:
            safe = _safe_href(link.href, allow_external=allow_external_links)
            if safe is None:
                continue
            parts.append(f'<p><a href="{safe}">{html.escape(link.href)}</a></p>')
        for fence in parsed.code_fences:
            parts.append(
                f'<pre><code data-lang="{html.escape(fence.language, quote=True)}"></code></pre>'
            )
        parts.append(f'<pre class="source">{escaped}</pre>')
        parts.append("</article>")
        body = "".join(parts)
        if _SCRIPT_RE.search(body):
            body = "<article><p>Preview rejected: disallowed tags</p></article>"

    digest = hashlib.sha256(body.encode()).hexdigest()
    return MarkdownPreview(
        source_hash=parsed.input_hash,
        sanitizer_version=SANITIZER_VERSION,
        html=body,
        html_hash=digest,
    )


def preview_contains_script(preview: MarkdownPreview) -> bool:
    return bool(_SCRIPT_RE.search(preview.html))
