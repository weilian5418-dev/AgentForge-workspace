"""Versioned retrieval and context handoff (D14)."""

from agentforge.retrieval.actors import RetrievalActorError, resolve_actor
from agentforge.retrieval.audit import build_query_audit, coverage_view, redact_for_log
from agentforge.retrieval.budgets import ContextBudget, select_context_items
from agentforge.retrieval.contexts import build_context_pack, render_context_message
from agentforge.retrieval.exclude import ExclusionDecision, apply_index_exclusion, classify_file
from agentforge.retrieval.extracts import (
    decode_text_profile,
    extract_markdown_sections,
    extract_pptx_text_notes,
)
from agentforge.retrieval.indexer import process_index_operation, publish_index_generation
from agentforge.retrieval.invalidation import (
    diff_source_manifests,
    invalidate_dependents,
    reuse_unchanged_extraction,
    revalidate_cached_result,
)
from agentforge.retrieval.locations import map_document_location
from agentforge.retrieval.offsets import OffsetMap, build_offset_map
from agentforge.retrieval.queries import run_authorized_literal_search, search_paths
from agentforge.retrieval.registry import default_parser_registry
from agentforge.retrieval.repository import (
    RetrievalRepositoryError,
    claim_operation,
    commit_generation,
    request_index,
)
from agentforge.retrieval.retention import drop_derived_generation, pin_generation
from agentforge.retrieval.scopes import (
    ScopeError,
    authorize_context_recipient,
    authorize_fragment_read,
    authorize_search_scope,
    path_in_scopes,
    resolve_effective_read_scope,
    scope_hash,
)
from agentforge.retrieval.slices import issue_slice_ref, normalize_range, read_slice
from agentforge.retrieval.sources import (
    SourceAdapterError,
    SourceRegistry,
    build_binding_hash,
    default_source_registry,
)
from agentforge.retrieval.summaries import build_extractive_summary, request_model_summary
from agentforge.retrieval.symbols import PythonSymbolExtractor, extract_symbols_for_path
from agentforge.retrieval.transfers import (
    append_actual_transfer_manifest,
    validate_recipient_binding,
)

__all__ = [
    "ContextBudget",
    "ExclusionDecision",
    "OffsetMap",
    "PythonSymbolExtractor",
    "RetrievalActorError",
    "RetrievalRepositoryError",
    "ScopeError",
    "SourceAdapterError",
    "SourceRegistry",
    "append_actual_transfer_manifest",
    "apply_index_exclusion",
    "authorize_context_recipient",
    "authorize_fragment_read",
    "authorize_search_scope",
    "build_binding_hash",
    "build_context_pack",
    "build_extractive_summary",
    "build_offset_map",
    "build_query_audit",
    "claim_operation",
    "classify_file",
    "commit_generation",
    "coverage_view",
    "decode_text_profile",
    "default_parser_registry",
    "default_source_registry",
    "diff_source_manifests",
    "drop_derived_generation",
    "extract_markdown_sections",
    "extract_pptx_text_notes",
    "extract_symbols_for_path",
    "invalidate_dependents",
    "issue_slice_ref",
    "map_document_location",
    "normalize_range",
    "path_in_scopes",
    "pin_generation",
    "process_index_operation",
    "publish_index_generation",
    "read_slice",
    "redact_for_log",
    "render_context_message",
    "request_index",
    "request_model_summary",
    "resolve_actor",
    "resolve_effective_read_scope",
    "revalidate_cached_result",
    "reuse_unchanged_extraction",
    "run_authorized_literal_search",
    "scope_hash",
    "search_paths",
    "select_context_items",
    "validate_recipient_binding",
]
