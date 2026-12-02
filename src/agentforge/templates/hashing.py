"""Canonical template / preview / export hashing (algorithm versions are explicit)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.storage.hashing import normalize_for_hash

TEMPLATE_HASH_ALGO_VERSION = "template-hash-v1"
PREVIEW_HASH_ALGO_VERSION = "template-preview-hash-v1"
EXPORT_HASH_ALGO_VERSION = "template-export-hash-v1"


def canonical_json_bytes(value: Any) -> bytes:
    """Stable UTF-8 JSON: sorted keys, no floats/NaN, no trailing whitespace."""
    normalized = normalize_for_hash(value)
    encoded = json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    )
    return encoded.encode("utf-8")


def canonical_template_bytes(document: TemplateDocumentV3) -> bytes:
    """Canonical bytes for a v3 document. Content hash is never part of the document."""
    # exclude_none keeps "default missing" distinct from an emitted null default.
    payload = document.model_dump(mode="json", by_alias=True, exclude_none=True)
    if "contentHash" in payload or "content_hash" in payload:
        raise ValueError("Template document must not embed its own content hash")
    return canonical_json_bytes(payload)


def compute_template_content_hash(document: TemplateDocumentV3) -> str:
    return hashlib.sha256(canonical_template_bytes(document)).hexdigest()


def compute_preview_hash(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(snapshot)).hexdigest()


def compute_export_hash(yaml_utf8: bytes) -> str:
    return hashlib.sha256(yaml_utf8).hexdigest()
