"""Collaboration template reuse (D15 / BE-16).

Keep this package init lightweight: ``python -m agentforge.templates.parse_worker``
must start without importing planning/service graphs.
"""

from agentforge.templates.contracts import detect_template_version
from agentforge.templates.hashing import (
    TEMPLATE_HASH_ALGO_VERSION,
    canonical_template_bytes,
    compute_template_content_hash,
)
from agentforge.templates.yaml_codec import load_strict_document, parse_template_bytes

__all__ = [
    "TEMPLATE_HASH_ALGO_VERSION",
    "canonical_template_bytes",
    "compute_template_content_hash",
    "detect_template_version",
    "load_strict_document",
    "parse_template_bytes",
]
