"""Resource and structural limits for portable template parsing."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TemplateLimits:
    """Hard caps for YAML bytes, structure, and helper lifecycle."""

    max_yaml_bytes: int = 256 * 1024
    max_http_json_bytes: int = 1024 * 1024
    max_depth: int = 24
    max_nodes: int = 8_000
    max_scalar_bytes: int = 16 * 1024
    max_parameters: int = 64
    max_roles: int = 32
    max_stages: int = 32
    max_work_packages: int = 64
    max_deliverables_per_wp: int = 32
    max_diagnostics: int = 128
    max_resolved_document_bytes: int = 1024 * 1024
    max_preview_payload_bytes: int = 2 * 1024 * 1024
    parse_helper_timeout_seconds: float = 5.0
    parse_helper_stdout_bytes: int = 2 * 1024 * 1024
    parse_helper_stderr_bytes: int = 64 * 1024
    max_concurrent_helpers: int = 1


DEFAULT_TEMPLATE_LIMITS = TemplateLimits()
