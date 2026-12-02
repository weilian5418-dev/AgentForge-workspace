"""Approved document validator profiles keyed by (id, version)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from agentforge.contracts.documents import (
    DOCUMENT_VALIDATOR_KEYS,
    MARKDOWN_RESOURCES,
    MARKDOWN_SOURCES,
    MARKDOWN_STRUCTURE,
    PPTX_CONTENT,
    PPTX_LAYOUT,
    PPTX_PACKAGE,
    PPTX_RENDER,
    MarkdownResourcesConfig,
    MarkdownSourcesConfig,
    MarkdownStructureConfig,
    PptxContentConfig,
    PptxLayoutConfig,
    PptxPackageConfig,
    PptxRenderConfig,
    validator_key,
)

ConfigParser = Callable[[dict[str, Any]], dict[str, Any]]


def _parse(model_type: type[Any], config: dict[str, Any]) -> dict[str, Any]:
    try:
        model = model_type.model_validate(config)
    except ValidationError as exc:
        raise ValueError(f"invalid document validator config: {exc}") from exc
    dumped: dict[str, Any] = model.model_dump(mode="json", by_alias=True)
    return dumped


def canonical_config_hash(config: dict[str, Any]) -> str:
    raw = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DocumentValidatorProfile:
    validator_id: str
    version: str
    description: str
    artifact_kinds: frozenset[str]
    parse_config: ConfigParser

    @property
    def key(self) -> tuple[str, str]:
        return (self.validator_id, self.version)

    @property
    def qualified_id(self) -> str:
        return validator_key(self.validator_id, self.version)


_PROFILES: dict[tuple[str, str], DocumentValidatorProfile] = {
    MARKDOWN_STRUCTURE: DocumentValidatorProfile(
        validator_id=MARKDOWN_STRUCTURE[0],
        version=MARKDOWN_STRUCTURE[1],
        description="Markdown required sections and bounded AST structure",
        artifact_kinds=frozenset({"markdown"}),
        parse_config=lambda c: _parse(MarkdownStructureConfig, c),
    ),
    MARKDOWN_RESOURCES: DocumentValidatorProfile(
        validator_id=MARKDOWN_RESOURCES[0],
        version=MARKDOWN_RESOURCES[1],
        description="Markdown anchors, local resources, and link policy",
        artifact_kinds=frozenset({"markdown"}),
        parse_config=lambda c: _parse(MarkdownResourcesConfig, c),
    ),
    MARKDOWN_SOURCES: DocumentValidatorProfile(
        validator_id=MARKDOWN_SOURCES[0],
        version=MARKDOWN_SOURCES[1],
        description="Declared SourceRef completeness and hash binding",
        artifact_kinds=frozenset({"markdown"}),
        parse_config=lambda c: _parse(MarkdownSourcesConfig, c),
    ),
    PPTX_PACKAGE: DocumentValidatorProfile(
        validator_id=PPTX_PACKAGE[0],
        version=PPTX_PACKAGE[1],
        description="PPTX ZIP/XML package safety and OPC relationships",
        artifact_kinds=frozenset({"pptx"}),
        parse_config=lambda c: _parse(PptxPackageConfig, c),
    ),
    PPTX_CONTENT: DocumentValidatorProfile(
        validator_id=PPTX_CONTENT[0],
        version=PPTX_CONTENT[1],
        description="PPTX slide sequence, titles, notes, and media refs",
        artifact_kinds=frozenset({"pptx"}),
        parse_config=lambda c: _parse(PptxContentConfig, c),
    ),
    PPTX_RENDER: DocumentValidatorProfile(
        validator_id=PPTX_RENDER[0],
        version=PPTX_RENDER[1],
        description="Fixed-environment all-page PPTX render",
        artifact_kinds=frozenset({"pptx"}),
        parse_config=lambda c: _parse(PptxRenderConfig, c),
    ),
    PPTX_LAYOUT: DocumentValidatorProfile(
        validator_id=PPTX_LAYOUT[0],
        version=PPTX_LAYOUT[1],
        description="Bounded layout heuristics over rendered page evidence",
        artifact_kinds=frozenset({"pptx"}),
        parse_config=lambda c: _parse(PptxLayoutConfig, c),
    ),
}


def default_document_profiles() -> dict[tuple[str, str], DocumentValidatorProfile]:
    assert set(_PROFILES) == DOCUMENT_VALIDATOR_KEYS
    return dict(_PROFILES)


def profile_for(validator_id: str, version: str) -> DocumentValidatorProfile:
    key = (validator_id, version)
    if key not in _PROFILES:
        raise KeyError(validator_key(validator_id, version))
    return _PROFILES[key]


def validate_document_config(
    validator_id: str,
    version: str,
    config: dict[str, Any],
    *,
    artifact_kind: str | None = None,
) -> tuple[dict[str, Any], str]:
    profile = profile_for(validator_id, version)
    if artifact_kind is not None and artifact_kind not in profile.artifact_kinds:
        raise ValueError(f"{profile.qualified_id} does not apply to artifact kind {artifact_kind}")
    canonical = profile.parse_config(config)
    return canonical, canonical_config_hash(canonical)
