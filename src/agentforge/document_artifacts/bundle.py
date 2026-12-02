"""Fixed DocumentBundle construction from authorized content objects."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.common import dump_contract, normalize_relative_path
from agentforge.contracts.documents import (
    DOCUMENTS_SCHEMA_VERSION,
    BundleFileEntry,
    DocumentBundle,
    ResourceRef,
    SourceRef,
)
from agentforge.document_artifacts.sources import SourceAccessError, validate_source_refs

MAX_BUNDLE_FILES = 5000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_BUNDLE_BYTES = 64 * 1024 * 1024


class BundleBuildError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class BundleFileInput:
    relative_path: str
    content_hash: str
    media_type: str
    origin_ref: str | None = None


AuthorizeObject = Callable[[str, str], bool]


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_scopes(scopes: Sequence[str]) -> list[str]:
    normalized: list[str] = []
    for raw in scopes:
        text = str(raw)
        directory = text.endswith(("/", "\\"))
        base = normalize_relative_path(text.rstrip("/\\"))
        normalized.append(base + "/" if directory else base)
    return normalized


def _scope_allows(path: str, scopes: Sequence[str]) -> bool:
    for scope in scopes:
        if scope.endswith("/"):
            prefix = scope
            root = scope.rstrip("/")
            if path == root or path.startswith(prefix):
                return True
            continue
        if path == scope or path.startswith(scope + "/"):
            return True
    return False


def resolve_within_bundle(entry_relative_path: str, href: str, known_paths: set[str]) -> str:
    """Resolve a relative href against the entry file directory; stay inside the bundle."""
    target = href.strip()
    if not target or target.startswith(
        ("#", "http://", "https://", "data:", "javascript:", "file:")
    ):
        raise BundleBuildError("not_bundle_path", f"href is not a bundle-relative path: {href}")
    if "\\" in target or ":" in target or "\x00" in target:
        raise BundleBuildError("path_escape", f"unsafe href: {href}")
    base_dir = PurePosixPath(entry_relative_path).parent
    combined = PurePosixPath(base_dir, target)
    parts: list[str] = []
    for part in combined.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                raise BundleBuildError("path_escape", f"href escapes bundle: {href}")
            parts.pop()
            continue
        parts.append(part)
    resolved = "/".join(parts)
    if not resolved or resolved not in known_paths:
        raise BundleBuildError("resource_missing", f"bundle path not listed: {resolved or href}")
    # Case-fold collision guard against known set.
    folded = {path.casefold(): path for path in known_paths}
    if resolved.casefold() in folded and folded[resolved.casefold()] != resolved:
        raise BundleBuildError("path_case_collision", f"case-folded collision for {resolved}")
    return resolved


def build_document_bundle(
    *,
    store: ArtifactStore,
    project_id: str,
    run_id: str,
    entry_candidate_id: str,
    entry_content_hash: str,
    entry_relative_path: str,
    contract_hash: str,
    approved_scopes: Sequence[str],
    files: Sequence[BundleFileInput],
    source_refs: Sequence[SourceRef] | Sequence[Mapping[str, Any]] = (),
    authorize_object: AuthorizeObject | None = None,
) -> DocumentBundle:
    if not files:
        raise BundleBuildError("empty_bundle", "DocumentBundle requires at least one file")
    if len(files) > MAX_BUNDLE_FILES:
        raise BundleBuildError("file_limit", f"Bundle exceeds {MAX_BUNDLE_FILES} files")
    if not approved_scopes:
        raise BundleBuildError("scope_required", "approvedScopes must be non-empty")

    try:
        entry_path = normalize_relative_path(entry_relative_path)
        normalized_scopes = _normalize_scopes(approved_scopes)
    except ValueError as exc:
        raise BundleBuildError("unsafe_path", str(exc)) from exc

    entries: list[BundleFileEntry] = []
    seen: set[str] = set()
    folded: set[str] = set()
    total = 0
    for item in files:
        try:
            path = normalize_relative_path(item.relative_path)
        except ValueError as exc:
            raise BundleBuildError("unsafe_path", str(exc)) from exc
        if path in seen:
            raise BundleBuildError("duplicate_path", f"duplicate relativePath: {path}")
        if path.casefold() in folded:
            raise BundleBuildError("path_case_collision", f"case-folded collision: {path}")
        if not _scope_allows(path, normalized_scopes):
            raise BundleBuildError("scope_denied", f"path outside approvedScopes: {path}")
        if authorize_object is not None and not authorize_object(project_id, item.content_hash):
            raise BundleBuildError(
                "object_unauthorized",
                f"content object not authorized for project: {item.content_hash}",
            )
        if not store.has(item.content_hash):
            raise BundleBuildError("object_missing", f"content object missing: {item.content_hash}")
        data = store.get_bytes(item.content_hash)
        if len(data) > MAX_FILE_BYTES:
            raise BundleBuildError("file_too_large", f"file exceeds budget: {path}")
        total += len(data)
        if total > MAX_BUNDLE_BYTES:
            raise BundleBuildError("bundle_too_large", "bundle exceeds total byte budget")
        digest = hashlib.sha256(data).hexdigest()
        if digest != item.content_hash:
            raise BundleBuildError("hash_mismatch", f"stored bytes do not match hash for {path}")
        seen.add(path)
        folded.add(path.casefold())
        entries.append(
            BundleFileEntry(
                relative_path=path,
                content_hash=item.content_hash,
                size=len(data),
                media_type=item.media_type,
                origin_ref=item.origin_ref,
            )
        )

    if entry_path not in seen:
        raise BundleBuildError("entry_missing", "entryRelativePath is not in files")
    entry = next(e for e in entries if e.relative_path == entry_path)
    if entry.content_hash != entry_content_hash:
        raise BundleBuildError(
            "entry_hash_mismatch",
            "entryContentHash does not match the entry file contentHash",
        )

    parsed_sources = [
        ref if isinstance(ref, SourceRef) else SourceRef.model_validate(ref) for ref in source_refs
    ]
    try:
        validate_source_refs(
            parsed_sources,
            project_id=project_id,
            authorize_object=authorize_object,
            store=store,
        )
    except SourceAccessError as exc:
        raise BundleBuildError(exc.code, exc.message) from exc

    ordered_files = sorted(entries, key=lambda e: e.relative_path)
    source_versions_hash = _canonical_hash(
        {
            "sources": [
                {
                    "sourceId": ref.source_id,
                    "kind": ref.kind,
                    "contentHash": ref.content_hash,
                    "extractorVersion": ref.extractor_version,
                    "snapshotObjectHash": ref.snapshot_object_hash,
                }
                for ref in sorted(parsed_sources, key=lambda r: r.source_id)
            ]
        }
    )
    identity = {
        "schemaVersion": DOCUMENTS_SCHEMA_VERSION,
        "projectId": project_id,
        "runId": run_id,
        "entryCandidateId": entry_candidate_id,
        "entryContentHash": entry_content_hash,
        "entryRelativePath": entry_path,
        "contractHash": contract_hash,
        "approvedScopes": normalized_scopes,
        "files": [
            {
                "relativePath": e.relative_path,
                "contentHash": e.content_hash,
                "size": e.size,
                "mediaType": e.media_type,
                "originRef": e.origin_ref,
            }
            for e in ordered_files
        ],
        "sourceRefs": [
            dump_contract(ref) for ref in sorted(parsed_sources, key=lambda r: r.source_id)
        ],
        "sourceVersionsHash": source_versions_hash,
    }
    canonical = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    bundle_hash = hashlib.sha256(canonical).hexdigest()
    # Persist identity under its own content hash so retrieval can expand files (R06).
    stored = store.put_bytes(canonical)
    if stored != bundle_hash:
        raise BundleBuildError("bundle_hash_mismatch", "stored identity hash mismatch")
    return DocumentBundle.model_validate(
        {
            **identity,
            "bundleHash": bundle_hash,
        }
    )


def resource_refs_from_bundle(bundle: DocumentBundle) -> list[ResourceRef]:
    return [
        ResourceRef(
            bundle_path=entry.relative_path,
            content_hash=entry.content_hash,
            media_type=entry.media_type,
            size_bytes=entry.size,
            origin_ref=entry.origin_ref,
        )
        for entry in bundle.files
    ]
