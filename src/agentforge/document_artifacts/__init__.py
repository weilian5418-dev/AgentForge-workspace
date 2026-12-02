"""Markdown / PPTX document artifact adapters (D13)."""

from agentforge.document_artifacts.bundle import (
    BundleBuildError,
    BundleFileInput,
    build_document_bundle,
    resolve_within_bundle,
)
from agentforge.document_artifacts.markdown_checks import (
    check_markdown_structure_config,
    check_markdown_structure_requirements,
)
from agentforge.document_artifacts.markdown_parser import parse_markdown_bytes
from agentforge.document_artifacts.markdown_preview import render_safe_preview
from agentforge.document_artifacts.markdown_resources import (
    check_markdown_resources,
    check_markdown_sources,
)
from agentforge.document_artifacts.pptx_checks import check_pptx_content, check_pptx_package
from agentforge.document_artifacts.pptx_generation import SlideDeckSpec, generate_pptx
from agentforge.document_artifacts.registry import (
    DocumentValidatorProfile,
    canonical_config_hash,
    default_document_profiles,
    profile_for,
    validate_document_config,
)
from agentforge.document_artifacts.sources import SourceAccessError, validate_source_refs

__all__ = [
    "BundleBuildError",
    "BundleFileInput",
    "DocumentValidatorProfile",
    "SlideDeckSpec",
    "SourceAccessError",
    "build_document_bundle",
    "canonical_config_hash",
    "check_markdown_resources",
    "check_markdown_sources",
    "check_markdown_structure_config",
    "check_markdown_structure_requirements",
    "check_pptx_content",
    "check_pptx_package",
    "default_document_profiles",
    "generate_pptx",
    "parse_markdown_bytes",
    "profile_for",
    "render_safe_preview",
    "resolve_within_bundle",
    "validate_document_config",
    "validate_source_refs",
]
