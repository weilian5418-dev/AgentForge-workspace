"""Resource target resolution for tool arguments — no automatic fetch."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


class ResourceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_resource_targets(
    arguments: dict[str, Any],
    *,
    allowed_schemes: frozenset[str] | None = None,
) -> list[str]:
    """Extract path/URL-like targets from arguments for the input manifest.

    Does not read files or follow links. file:// and unexpected schemes are denied
    unless explicitly allowlisted for a later authorized resource-read capability.
    """
    allowed = allowed_schemes or frozenset()
    targets: list[str] = []

    def walk(node: Any, key: str | None = None) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k))
        elif isinstance(node, list):
            for item in node:
                walk(item, key)
        elif isinstance(node, str):
            lowered_key = (key or "").lower()
            if "url" in lowered_key or "uri" in lowered_key or "://" in node:
                parsed = urlparse(node)
                if parsed.scheme:
                    if parsed.scheme not in allowed:
                        raise ResourceError(
                            "resource_scheme_forbidden",
                            f"Resource scheme {parsed.scheme} is not authorized for this call",
                        )
                    targets.append(node)
            elif lowered_key in {"path", "file", "filepath", "filename"}:
                if node.startswith("/") or ".." in node.replace("\\", "/").split("/"):
                    raise ResourceError(
                        "path_out_of_scope",
                        "Absolute or escaping paths are not authorized without a grant",
                    )
                targets.append(node)

    walk(arguments)
    return targets
