"""Durable slice descriptor registry — process-local cache + content-addressed store (R04)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentforge.contracts.retrieval import SliceRange
from agentforge.retrieval.slices import SliceDescriptor

_MEMORY: dict[str, SliceDescriptor] = {}


def _descriptor_payload(descriptor: SliceDescriptor) -> dict[str, Any]:
    return {
        "schemaVersion": descriptor.schema_version,
        "sourceSnapshotId": descriptor.source_snapshot_id,
        "sourceBindingHash": descriptor.source_binding_hash,
        "fileId": descriptor.file_id,
        "relativePath": descriptor.relative_path,
        "contentHash": descriptor.content_hash,
        "range": descriptor.range.model_dump(by_alias=True),
        "extractorVersion": descriptor.extractor_version,
        "generationId": descriptor.generation_id,
    }


def _from_payload(payload: dict[str, Any]) -> SliceDescriptor:
    return SliceDescriptor(
        schema_version=str(payload.get("schemaVersion") or "1"),
        source_snapshot_id=str(payload["sourceSnapshotId"]),
        source_binding_hash=str(payload["sourceBindingHash"]),
        file_id=str(payload["fileId"]),
        relative_path=str(payload["relativePath"]),
        content_hash=str(payload["contentHash"]),
        range=SliceRange.model_validate(payload["range"]),
        extractor_version=str(payload.get("extractorVersion") or "extract-utf8-v1"),
        generation_id=payload.get("generationId"),
    )


def remember(slice_ref: str, descriptor: SliceDescriptor) -> None:
    _MEMORY[slice_ref] = descriptor


def recall(slice_ref: str) -> SliceDescriptor | None:
    return _MEMORY.get(slice_ref)


def clear_memory() -> None:
    _MEMORY.clear()


def persist_to_store(store: Any, slice_ref: str, descriptor: SliceDescriptor) -> str:
    """Write descriptor JSON to the object store; also keep a ref→hash sidecar index."""
    raw = json.dumps(_descriptor_payload(descriptor), sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    content_hash = str(store.put_bytes(raw))
    index_root = Path(store.root) / ".slice_refs"
    index_root.mkdir(parents=True, exist_ok=True)
    (index_root / f"{slice_ref}.ref").write_text(content_hash, encoding="utf-8")
    remember(slice_ref, descriptor)
    return content_hash


def load_from_store(store: Any, slice_ref: str) -> SliceDescriptor | None:
    cached = recall(slice_ref)
    if cached is not None:
        return cached
    index_path = Path(store.root) / ".slice_refs" / f"{slice_ref}.ref"
    if not index_path.is_file():
        return None
    content_hash = index_path.read_text(encoding="utf-8").strip()
    if not content_hash or not store.has(content_hash):
        return None
    payload = json.loads(store.get_bytes(content_hash).decode("utf-8"))
    descriptor = _from_payload(payload)
    remember(slice_ref, descriptor)
    return descriptor


def persist_pack_manifest(store: Any, payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return str(store.put_bytes(raw))


def load_pack_manifest(store: Any, manifest_object_ref: str) -> dict[str, Any]:
    payload = json.loads(store.get_bytes(manifest_object_ref).decode("utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("pack manifest JSON root must be an object")
    return payload
