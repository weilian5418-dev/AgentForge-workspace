"""Deterministic Markdown structure checks (D13-03)."""

from __future__ import annotations

from dataclasses import dataclass

from agentforge.contracts.documents import (
    MARKDOWN_STRUCTURE,
    CriterionCoverage,
    DocumentCheckOutcome,
    DocumentFinding,
    DocumentLocation,
    MarkdownRequirements,
    MarkdownStructureConfig,
    SectionRequirement,
)
from agentforge.document_artifacts.markdown_parser import (
    MarkdownHeading,
    ParsedMarkdown,
    normalize_heading_text,
    parse_markdown_bytes,
    section_body_character_count,
)


@dataclass(frozen=True, slots=True)
class RequiredSectionSpec:
    criterion_id: str
    heading: str
    aliases: tuple[str, ...]
    minimum_characters: int


def _specs_from_structure_config(config: MarkdownStructureConfig) -> list[RequiredSectionSpec]:
    specs: list[RequiredSectionSpec] = []
    for index, heading in enumerate(config.required_sections, start=1):
        specs.append(
            RequiredSectionSpec(
                criterion_id=f"doc.section.{index}",
                heading=heading,
                aliases=(),
                minimum_characters=config.minimum_section_characters,
            )
        )
    return specs


def _specs_from_requirements(requirements: MarkdownRequirements) -> list[RequiredSectionSpec]:
    floor = requirements.minimum_section_characters
    specs: list[RequiredSectionSpec] = []
    for section in requirements.required_sections:
        specs.append(
            RequiredSectionSpec(
                criterion_id=section.criterion_id,
                heading=section.heading,
                aliases=tuple(section.aliases),
                minimum_characters=max(section.minimum_characters, floor),
            )
        )
    return specs


def _match_heading(
    required: RequiredSectionSpec,
    headings: list[MarkdownHeading],
) -> list[MarkdownHeading]:
    targets = {normalize_heading_text(required.heading)}
    targets.update(normalize_heading_text(alias) for alias in required.aliases)
    return [heading for heading in headings if heading.normalized in targets]


def _location(
    *,
    path: str,
    line: int | None = None,
    section_id: str | None = None,
) -> DocumentLocation:
    return DocumentLocation(
        kind="markdown",
        relative_path=path,
        line=line,
        section_id=section_id,
    )


def _finding(
    *,
    code: str,
    severity: str,
    criterion_id: str,
    message: str,
    path: str,
    line: int | None = None,
    section_id: str | None = None,
    repair: str | None = None,
) -> DocumentFinding:
    return DocumentFinding(
        code=code,
        severity=severity,  # type: ignore[arg-type]
        criterion_id=criterion_id,
        location=_location(path=path, line=line, section_id=section_id),
        message=message,
        suggested_repair=repair,
    )


def _heading_level_skips(headings: list[MarkdownHeading]) -> list[MarkdownHeading]:
    bad: list[MarkdownHeading] = []
    previous = 0
    for heading in headings:
        if previous == 0:
            previous = heading.level
            continue
        if heading.level > previous + 1:
            bad.append(heading)
        previous = heading.level
    return bad


def check_markdown_structure(
    parsed: ParsedMarkdown,
    *,
    required: list[RequiredSectionSpec],
    source_text: str | None = None,
    allow_raw_html: bool = False,
    fail_on_level_skip: bool = True,
) -> DocumentCheckOutcome:
    validator_id, validator_version = MARKDOWN_STRUCTURE
    safe_path = parsed.source_path.replace("/", ".").replace("\\", ".")
    evidence = [f"content:{parsed.input_hash}", f"path:{safe_path}"]

    if parsed.blocked:
        return DocumentCheckOutcome(
            validator_id=validator_id,
            validator_version=validator_version,
            status="blocked",
            findings=[
                _finding(
                    code=parsed.blocked_code or "markdown_blocked",
                    severity="error",
                    criterion_id="doc.structure",
                    message=parsed.blocked_message or "Markdown parse blocked",
                    path=parsed.source_path,
                )
            ],
            coverage=[
                CriterionCoverage(criterion_id="doc.structure", status="blocked", finding_codes=[])
            ],
            evidence_refs=evidence,
            message=parsed.blocked_message or "blocked",
        )

    findings: list[DocumentFinding] = []
    coverage: list[CriterionCoverage] = []

    # Document-level hygiene findings attach to doc.structure.
    hygiene_codes: list[str] = []
    if not allow_raw_html:
        for line, snippet in parsed.html_locations:
            findings.append(
                _finding(
                    code="markdown_raw_html",
                    severity="error",
                    criterion_id="doc.structure",
                    message=f"Raw HTML is not allowed: {snippet}",
                    path=parsed.source_path,
                    line=line,
                    repair="Remove HTML tags or enable allowRawHtml in an approved contract revision",
                )
            )
            hygiene_codes.append("markdown_raw_html")
    for line in parsed.control_char_lines:
        findings.append(
            _finding(
                code="markdown_control_char",
                severity="error",
                criterion_id="doc.structure",
                message="Line contains disallowed control characters",
                path=parsed.source_path,
                line=line,
            )
        )
        hygiene_codes.append("markdown_control_char")
    for line in parsed.overlong_lines:
        findings.append(
            _finding(
                code="markdown_overlong_line",
                severity="warning",
                criterion_id="doc.structure",
                message="Line exceeds the bounded length budget",
                path=parsed.source_path,
                line=line,
            )
        )
        hygiene_codes.append("markdown_overlong_line")

    if fail_on_level_skip:
        for heading in _heading_level_skips(parsed.headings):
            findings.append(
                _finding(
                    code="markdown_heading_level_skip",
                    severity="error",
                    criterion_id="doc.structure",
                    message=(
                        f"Heading level jumps to h{heading.level} at line {heading.line} "
                        f"({heading.text})"
                    ),
                    path=parsed.source_path,
                    line=heading.line,
                    section_id=heading.section_id,
                )
            )
            hygiene_codes.append("markdown_heading_level_skip")

    structure_errors = [
        f for f in findings if f.criterion_id == "doc.structure" and f.severity == "error"
    ]
    hygiene_status = "failed" if structure_errors else "passed"
    coverage.append(
        CriterionCoverage(
            criterion_id="doc.structure",
            status=hygiene_status,  # type: ignore[arg-type]
            finding_codes=sorted(set(hygiene_codes)),
        )
    )

    # Required sections: each criterion satisfied by exactly one heading match.
    claimed_lines: set[int] = set()
    for spec in required:
        matches = _match_heading(spec, parsed.headings)
        codes: list[str] = []
        status = "passed"
        if not matches:
            findings.append(
                _finding(
                    code="markdown_section_missing",
                    severity="error",
                    criterion_id=spec.criterion_id,
                    message=f"Required section missing: {spec.heading}",
                    path=parsed.source_path,
                    repair=f"Add a heading matching '{spec.heading}'",
                )
            )
            codes.append("markdown_section_missing")
            status = "failed"
        else:
            # Prefer first unused match; duplicates of the same required criterion fail.
            unused = [m for m in matches if m.line not in claimed_lines]
            if not unused:
                findings.append(
                    _finding(
                        code="markdown_section_ambiguous",
                        severity="error",
                        criterion_id=spec.criterion_id,
                        message=(
                            f"Required section '{spec.heading}' cannot reuse a heading "
                            "already claimed by another criterion"
                        ),
                        path=parsed.source_path,
                        line=matches[0].line,
                        section_id=matches[0].section_id,
                    )
                )
                codes.append("markdown_section_ambiguous")
                status = "failed"
            else:
                chosen = unused[0]
                claimed_lines.add(chosen.line)
                if len(matches) > 1:
                    findings.append(
                        _finding(
                            code="markdown_section_duplicate",
                            severity="warning",
                            criterion_id=spec.criterion_id,
                            message=(
                                f"Multiple headings match required section '{spec.heading}'; "
                                f"using line {chosen.line}"
                            ),
                            path=parsed.source_path,
                            line=chosen.line,
                            section_id=chosen.section_id,
                        )
                    )
                    codes.append("markdown_section_duplicate")
                if spec.minimum_characters > 0 and source_text is not None:
                    # Body until next heading at same or higher level.
                    next_heading = None
                    for other in parsed.headings:
                        if other.line > chosen.line and other.level <= chosen.level:
                            next_heading = other
                            break
                    body_chars = section_body_character_count(source_text, chosen, next_heading)
                    if body_chars < spec.minimum_characters:
                        findings.append(
                            _finding(
                                code="markdown_section_too_short",
                                severity="error",
                                criterion_id=spec.criterion_id,
                                message=(
                                    f"Section '{chosen.text}' has {body_chars} characters; "
                                    f"minimum is {spec.minimum_characters}"
                                ),
                                path=parsed.source_path,
                                line=chosen.line,
                                section_id=chosen.section_id,
                            )
                        )
                        codes.append("markdown_section_too_short")
                        status = "failed"
        coverage.append(
            CriterionCoverage(
                criterion_id=spec.criterion_id,
                status=status,  # type: ignore[arg-type]
                finding_codes=codes,
            )
        )

    error_findings = [f for f in findings if f.severity == "error"]
    overall: str
    if error_findings:
        overall = "failed"
        message = f"{len(error_findings)} structure error(s)"
    else:
        overall = "passed"
        message = "markdown structure checks passed"

    return DocumentCheckOutcome(
        validator_id=validator_id,
        validator_version=validator_version,
        status=overall,  # type: ignore[arg-type]
        findings=findings,
        coverage=coverage,
        evidence_refs=evidence,
        message=message,
    )


def check_markdown_structure_config(
    data: bytes,
    config: MarkdownStructureConfig,
    *,
    source_path: str = "document.md",
) -> DocumentCheckOutcome:
    parsed = parse_markdown_bytes(
        data,
        source_path=source_path,
        allow_raw_html=config.allow_raw_html,
    )
    text = None
    if not parsed.blocked:
        text = data.decode("utf-8")
    return check_markdown_structure(
        parsed,
        required=_specs_from_structure_config(config),
        source_text=text,
        allow_raw_html=config.allow_raw_html,
    )


def check_markdown_structure_requirements(
    data: bytes,
    requirements: MarkdownRequirements,
    *,
    source_path: str = "document.md",
) -> DocumentCheckOutcome:
    parsed = parse_markdown_bytes(
        data,
        source_path=source_path,
        allow_raw_html=requirements.allow_raw_html,
    )
    text = None
    if not parsed.blocked:
        text = data.decode("utf-8")
    return check_markdown_structure(
        parsed,
        required=_specs_from_requirements(requirements),
        source_text=text,
        allow_raw_html=requirements.allow_raw_html,
    )


def section_requirements_from_config(config: MarkdownStructureConfig) -> list[SectionRequirement]:
    return [
        SectionRequirement(criterion_id=spec.criterion_id, heading=spec.heading)
        for spec in _specs_from_structure_config(config)
    ]
