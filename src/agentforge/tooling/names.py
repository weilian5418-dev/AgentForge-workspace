"""Stable tool identity, display names, and collision handling."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from agentforge.tooling.limits import DEFAULT_TOOLING_LIMITS, ToolingLimits

_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,255}$")


class ToolNameError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_original_name(name: str, *, limits: ToolingLimits | None = None) -> str:
    caps = limits or DEFAULT_TOOLING_LIMITS
    if not isinstance(name, str) or not name.strip():
        raise ToolNameError("invalid_tool_name", "Tool name is required")
    cleaned = name.strip()
    if len(cleaned.encode("utf-8")) > caps.max_tool_name_bytes:
        raise ToolNameError("tool_name_too_long", "Tool name exceeds byte limit")
    if not _TOOL_NAME_RE.match(cleaned):
        raise ToolNameError("invalid_tool_name", "Tool name has illegal characters")
    return cleaned


def display_name_for(original_name: str, *, override: str | None = None) -> str:
    if override is not None:
        text = override.strip()
        if not text:
            raise ToolNameError("invalid_display_name", "Display name cannot be empty")
        if len(text.encode("utf-8")) > DEFAULT_TOOLING_LIMITS.max_display_name_bytes:
            raise ToolNameError("display_name_too_long", "Display name exceeds byte limit")
        return text
    return original_name


def detect_name_collisions(names: list[str]) -> list[str]:
    """Return sorted list of names that appear more than once."""
    counts: dict[str, int] = {}
    for raw in names:
        name = validate_original_name(raw)
        counts[name] = counts.get(name, 0) + 1
    return sorted(name for name, count in counts.items() if count > 1)


def reject_or_disambiguate(
    names: list[str],
    *,
    allow_stable_suffix: bool = False,
) -> dict[str, str]:
    """Map original → stable identity; collisions rejected unless suffix allowed."""
    collisions = set(detect_name_collisions(names))
    if collisions and not allow_stable_suffix:
        raise ToolNameError(
            "tool_name_collision",
            f"Duplicate tool names: {', '.join(sorted(collisions))}",
        )
    result: dict[str, str] = {}
    seen: dict[str, int] = {}
    for raw in names:
        name = validate_original_name(raw)
        if name not in collisions:
            result[name] = name
            continue
        seen[name] = seen.get(name, 0) + 1
        # Stable suffix from occurrence index — not a security boundary.
        result[f"{name}#{seen[name]}"] = name
    return result


def compute_definition_hash(
    *,
    original_name: str,
    input_schema: dict[str, Any],
    output_schema: dict[str, Any] | None,
    description: str | None = None,
    annotations: dict[str, Any] | None = None,
) -> str:
    """Fingerprint the fixed tool definition. Annotations do not grant authority."""
    name = validate_original_name(original_name)
    payload = {
        "annotations": annotations or {},
        "description": description or "",
        "inputSchema": input_schema,
        "name": name,
        "outputSchema": output_schema,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
