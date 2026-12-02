"""Hard caps for MCP tooling — project policy, not MCP protocol limits."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ToolingLimits:
    """Parse-before / stream / catalog / lifecycle budgets (D16 §11.1)."""

    max_arguments_utf8_bytes: int = 64 * 1024
    max_arguments_depth: int = 16
    max_arguments_nodes: int = 2_000
    max_argument_keys: int = 64

    max_schema_utf8_bytes: int = 64 * 1024
    max_schema_depth: int = 24
    max_schema_nodes: int = 4_000
    max_schema_internal_refs: int = 64

    max_tools_per_catalog: int = 128
    max_catalog_pages: int = 16

    max_jsonrpc_frame_bytes: int = 1 * 1024 * 1024
    max_operation_result_bytes: int = 2 * 1024 * 1024
    max_display_text_bytes: int = 64 * 1024

    connect_seconds: int = 10
    initialize_seconds: int = 10
    list_tools_seconds: int = 15
    call_seconds: int = 60
    wall_deadline_seconds: int = 90

    max_progress_notifications: int = 256
    max_notification_bytes: int = 256 * 1024
    max_stderr_bytes: int = 64 * 1024

    default_call_concurrency: int = 1
    default_connect_concurrency: int = 1

    max_tool_name_bytes: int = 256
    max_display_name_bytes: int = 512
    max_description_bytes: int = 4_096


DEFAULT_TOOLING_LIMITS = ToolingLimits()
