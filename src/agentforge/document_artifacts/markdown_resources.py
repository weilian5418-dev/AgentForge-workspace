"""Markdown resource / anchor / source declaration checks (D13-04)."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from agentforge.contracts.documents import (
    MARKDOWN_RESOURCES,
    MARKDOWN_SOURCES,
    CriterionCoverage,
    DocumentBundle,
    DocumentCheckOutcome,
    DocumentFinding,
    DocumentLocation,
    MarkdownResourcesConfig,
    MarkdownSourcesConfig,
)
from agentforge.document_artifacts.bundle import BundleBuildError, resolve_within_bundle
from agentforge.document_artifacts.markdown_parser import (
    ParsedMarkdown,
    normalize_heading_text,
    parse_markdown_bytes,
)
from agentforge.document_artifacts.sources import SourceAccessError, validate_source_refs


def _finding(
    *,
    code: str,
    severity: str,
    criterion_id: str,
    message: str,
    path: str,
    line: int | None = None,
) -> DocumentFinding:
    return DocumentFinding(
        code=code,
        severity=severity,  # type: ignore[arg-type]
        criterion_id=criterion_id,
        location=DocumentLocation(kind="markdown", relative_path=path, line=line),
        message=message,
    )


def _anchor_ids(parsed: ParsedMarkdown) -> dict[str, list[int]]:
    anchors: dict[str, list[int]] = {}
    for heading in parsed.headings:
        key = normalize_heading_text(heading.text)
        anchors.setdefault(key, []).append(heading.line)
        # Also allow section_id fragment style without spaces.
        slug = key.replace(" ", "-")
        anchors.setdefault(slug, []).append(heading.line)
    return anchors


def check_markdown_resources(
    data: bytes,
    bundle: DocumentBundle,
    config: MarkdownResourcesConfig,
    *,
    source_path: str | None = None,
) -> DocumentCheckOutcome:
    path = source_path or bundle.entry_relative_path
    parsed = parse_markdown_bytes(data, source_path=path, allow_raw_html=False)
    evidence = [f"content:{parsed.input_hash}", f"bundle:{bundle.bundle_hash}"]
    if parsed.blocked:
        return DocumentCheckOutcome(
            validator_id=MARKDOWN_RESOURCES[0],
            validator_version=MARKDOWN_RESOURCES[1],
            status="blocked",
            findings=[
                _finding(
                    code=parsed.blocked_code or "markdown_blocked",
                    severity="error",
                    criterion_id="doc.resources",
                    message=parsed.blocked_message or "blocked",
                    path=path,
                )
            ],
            coverage=[
                CriterionCoverage(criterion_id="doc.resources", status="blocked", finding_codes=[])
            ],
            evidence_refs=evidence,
            message=parsed.blocked_message or "blocked",
        )

    known = {entry.relative_path for entry in bundle.files}
    anchors = _anchor_ids(parsed)
    findings: list[DocumentFinding] = []
    not_run_codes: list[str] = []

    # markdown-it may drop javascript:/file: links; still refuse them from source text.
    for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", data.decode("utf-8", errors="replace")):
        href = match.group(1).strip()
        lowered = href.casefold()
        if lowered.startswith(("javascript:", "file:", "vbscript:")):
            line = data.decode("utf-8", errors="replace")[: match.start()].count("\n") + 1
            findings.append(
                _finding(
                    code="markdown_dangerous_scheme",
                    severity="error",
                    criterion_id="doc.resources",
                    message=f"Disallowed URL scheme: {href}",
                    path=path,
                    line=line,
                )
            )

    for link in parsed.links:
        href = link.href.strip()
        if not href:
            findings.append(
                _finding(
                    code="markdown_empty_href",
                    severity="error",
                    criterion_id="doc.resources",
                    message="Empty link or image target",
                    path=path,
                    line=link.line,
                )
            )
            continue
        lowered = href.casefold()
        if href.startswith("#"):
            target = normalize_heading_text(href[1:].replace("-", " "))
            alt = href[1:].casefold()
            hits = anchors.get(target) or anchors.get(alt) or anchors.get(href[1:].casefold())
            if not hits:
                findings.append(
                    _finding(
                        code="markdown_anchor_missing",
                        severity="error",
                        criterion_id="doc.resources",
                        message=f"Anchor not found: {href}",
                        path=path,
                        line=link.line,
                    )
                )
            elif len(hits) > 1:
                findings.append(
                    _finding(
                        code="markdown_anchor_ambiguous",
                        severity="warning",
                        criterion_id="doc.resources",
                        message=f"Anchor is ambiguous: {href}",
                        path=path,
                        line=link.line,
                    )
                )
            continue
        if lowered.startswith(("javascript:", "file:", "vbscript:")):
            findings.append(
                _finding(
                    code="markdown_dangerous_scheme",
                    severity="error",
                    criterion_id="doc.resources",
                    message=f"Disallowed URL scheme: {href}",
                    path=path,
                    line=link.line,
                )
            )
            continue
        if lowered.startswith("data:"):
            if not config.allow_data_uri:
                findings.append(
                    _finding(
                        code="markdown_data_uri_forbidden",
                        severity="error",
                        criterion_id="doc.resources",
                        message="data: URIs are not allowed by policy",
                        path=path,
                        line=link.line,
                    )
                )
            continue
        if lowered.startswith(("http://", "https://")):
            parsed_url = urlparse(href)
            if not parsed_url.netloc:
                findings.append(
                    _finding(
                        code="markdown_external_invalid",
                        severity="error",
                        criterion_id="doc.resources",
                        message=f"Invalid external URL: {href}",
                        path=path,
                        line=link.line,
                    )
                )
                continue
            if config.external_link_policy == "offline":
                not_run_codes.append("external_link_not_checked")
                findings.append(
                    _finding(
                        code="external_link_not_checked",
                        severity="warning",
                        criterion_id="doc.resources",
                        message=f"External link not checked offline: {href}",
                        path=path,
                        line=link.line,
                    )
                )
            else:
                # authorized_probe requires a separate network grant — mark not_run here.
                not_run_codes.append("external_link_probe_unavailable")
                findings.append(
                    _finding(
                        code="external_link_probe_unavailable",
                        severity="warning",
                        criterion_id="doc.resources",
                        message=f"authorized_probe not available in this build: {href}",
                        path=path,
                        line=link.line,
                    )
                )
            continue
        try:
            resolve_within_bundle(bundle.entry_relative_path, href, known)
        except BundleBuildError as exc:
            findings.append(
                _finding(
                    code=f"markdown_{exc.code}",
                    severity="error",
                    criterion_id="doc.resources",
                    message=exc.message,
                    path=path,
                    line=link.line,
                )
            )

    errors = [f for f in findings if f.severity == "error"]
    if errors:
        status = "failed"
        message = f"{len(errors)} resource error(s)"
    elif not_run_codes and not errors:
        # Offline externals are recorded; local resources otherwise ok.
        status = "passed"
        message = "resources checked; external links not_run"
    else:
        status = "passed"
        message = "markdown resources passed"

    return DocumentCheckOutcome(
        validator_id=MARKDOWN_RESOURCES[0],
        validator_version=MARKDOWN_RESOURCES[1],
        status=status,  # type: ignore[arg-type]
        findings=findings,
        coverage=[
            CriterionCoverage(
                criterion_id="doc.resources",
                status="failed" if errors else "passed",
                finding_codes=sorted({f.code for f in findings}),
            )
        ],
        evidence_refs=evidence,
        message=message,
    )


def check_markdown_sources(
    bundle: DocumentBundle,
    config: MarkdownSourcesConfig,
    *,
    store: object | None = None,
    authorize_object: object | None = None,
) -> DocumentCheckOutcome:
    _ = authorize_object
    findings: list[DocumentFinding] = []
    if config.require_source_mapping and not bundle.source_refs:
        findings.append(
            _finding(
                code="markdown_sources_missing",
                severity="error",
                criterion_id="doc.sources",
                message="Source mapping is required but sourceRefs is empty",
                path=bundle.entry_relative_path,
            )
        )
    if store is not None:
        try:
            validate_source_refs(
                bundle.source_refs,
                project_id=bundle.project_id,
                store=store,  # type: ignore[arg-type]
                authorize_object=authorize_object,  # type: ignore[arg-type]
            )
        except SourceAccessError as exc:
            findings.append(
                _finding(
                    code=exc.code,
                    severity="error",
                    criterion_id="doc.sources",
                    message=exc.message,
                    path=bundle.entry_relative_path,
                )
            )
    for ref in bundle.source_refs:
        if ref.kind == "web_snapshot" and ref.snapshot_object_hash is None:
            findings.append(
                _finding(
                    code="markdown_web_snapshot_missing",
                    severity="error",
                    criterion_id="doc.sources",
                    message=f"web_snapshot lacks snapshot: {ref.source_id}",
                    path=bundle.entry_relative_path,
                )
            )
    errors = [f for f in findings if f.severity == "error"]
    status = "failed" if errors else "passed"
    return DocumentCheckOutcome(
        validator_id=MARKDOWN_SOURCES[0],
        validator_version=MARKDOWN_SOURCES[1],
        status=status,  # type: ignore[arg-type]
        findings=findings,
        coverage=[
            CriterionCoverage(
                criterion_id="doc.sources",
                status=status,  # type: ignore[arg-type]
                finding_codes=sorted({f.code for f in findings}),
            )
        ],
        evidence_refs=[f"bundle:{bundle.bundle_hash}"],
        message="markdown sources passed" if not errors else f"{len(errors)} source error(s)",
    )
