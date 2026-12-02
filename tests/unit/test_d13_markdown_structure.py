"""D13-03: Markdown bounded parse and structure findings."""

from __future__ import annotations

from agentforge.artifacts.store import ArtifactStore
from agentforge.artifacts.validators import default_registry
from agentforge.contracts.documents import MarkdownRequirements, MarkdownStructureConfig
from agentforge.document_artifacts.markdown_checks import (
    check_markdown_structure_config,
    check_markdown_structure_requirements,
)
from agentforge.document_artifacts.markdown_parser import parse_markdown_bytes


def test_chinese_headings_and_pass() -> None:
    text = """# 概述

一段说明文字，足够长。

## 实施步骤

1. 准备
2. 执行

## 验证结果

通过。
"""
    outcome = check_markdown_structure_config(
        text.encode(),
        MarkdownStructureConfig.model_validate(
            {
                "schemaVersion": "1",
                "requiredSections": ["概述", "实施步骤", "验证结果"],
                "minimumSectionCharacters": 2,
            }
        ),
        source_path="docs/guide.md",
    )
    assert outcome.status == "passed"
    assert {c.criterion_id for c in outcome.coverage} >= {
        "doc.structure",
        "doc.section.1",
        "doc.section.2",
        "doc.section.3",
    }


def test_missing_section_has_line_free_finding() -> None:
    text = "# 概述\n\n只有概述。\n"
    outcome = check_markdown_structure_config(
        text.encode(),
        MarkdownStructureConfig.model_validate(
            {
                "schemaVersion": "1",
                "requiredSections": ["概述", "验证结果"],
            }
        ),
    )
    assert outcome.status == "failed"
    missing = [f for f in outcome.findings if f.code == "markdown_section_missing"]
    assert len(missing) == 1
    assert missing[0].criterion_id == "doc.section.2"
    assert "验证结果" in missing[0].message


def test_alias_match_and_duplicate_warning() -> None:
    text = """# 总览

body

# Overview

more

# 细节

x
"""
    outcome = check_markdown_structure_requirements(
        text.encode(),
        MarkdownRequirements.model_validate(
            {
                "requiredSections": [
                    {
                        "criterionId": "doc.overview",
                        "heading": "概述",
                        "aliases": ["总览", "Overview"],
                    },
                    {"criterionId": "doc.detail", "heading": "细节"},
                ]
            }
        ),
    )
    assert outcome.status == "passed"
    assert any(f.code == "markdown_section_duplicate" for f in outcome.findings)


def test_raw_html_rejected_when_disallowed() -> None:
    text = "# 概述\n\nHello <script>x</script>\n"
    outcome = check_markdown_structure_config(
        text.encode(),
        MarkdownStructureConfig.model_validate(
            {
                "schemaVersion": "1",
                "requiredSections": ["概述"],
                "allowRawHtml": False,
            }
        ),
    )
    assert outcome.status == "failed"
    assert any(f.code == "markdown_raw_html" for f in outcome.findings)
    assert any(
        f.location.line is not None for f in outcome.findings if f.code == "markdown_raw_html"
    )


def test_heading_level_skip_failed() -> None:
    text = "# 概述\n\n### 跳级\n\nbody\n"
    outcome = check_markdown_structure_config(
        text.encode(),
        MarkdownStructureConfig.model_validate(
            {
                "schemaVersion": "1",
                "requiredSections": ["概述"],
            }
        ),
    )
    assert outcome.status == "failed"
    skip = next(f for f in outcome.findings if f.code == "markdown_heading_level_skip")
    assert skip.location.line is not None
    assert skip.location.line >= 3


def test_section_too_short() -> None:
    text = "# 概述\n\nx\n"
    outcome = check_markdown_structure_config(
        text.encode(),
        MarkdownStructureConfig.model_validate(
            {
                "schemaVersion": "1",
                "requiredSections": ["概述"],
                "minimumSectionCharacters": 20,
            }
        ),
    )
    assert outcome.status == "failed"
    assert any(f.code == "markdown_section_too_short" for f in outcome.findings)


def test_parse_budgets_block() -> None:
    parsed = parse_markdown_bytes(
        b"# title\n",
        source_path="a.md",
        max_bytes=4,
    )
    assert parsed.blocked
    assert parsed.blocked_code == "markdown_byte_budget"


def test_registry_markdown_structure_runs(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    content_hash = store.put_bytes("# 概述\n\n内容足够。\n".encode())
    validator = default_registry().get("markdown_structure", "1")
    outcome = validator.run(
        store=store,
        content_hash=content_hash,
        meta={
            "kind": "markdown",
            "relativePath": "docs/a.md",
            "config": {
                "schemaVersion": "1",
                "requiredSections": ["概述"],
                "minimumSectionCharacters": 2,
            },
        },
    )
    assert outcome.status == "passed"

    bad_hash = store.put_bytes("# 别的\n\nnope\n".encode())
    failed = validator.run(
        store=store,
        content_hash=bad_hash,
        meta={
            "kind": "markdown",
            "config": {"schemaVersion": "1", "requiredSections": ["概述"]},
        },
    )
    assert failed.status == "failed"
    assert "markdown_section_missing" in failed.message or "error" in failed.message
