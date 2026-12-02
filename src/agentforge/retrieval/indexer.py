"""Index build staging and atomic generation publish (D14-06)."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from agentforge.driver.binding import sha256_hex
from agentforge.retrieval.exclude import apply_index_exclusion
from agentforge.retrieval.extracts import EXTRACTOR_VERSION, decode_text_profile
from agentforge.retrieval.repository import (
    RetrievalRepositoryError,
    claim_operation,
    commit_generation,
)
from agentforge.retrieval.sources import FixedSourceDescriptor, SourceAdapterError
from agentforge.storage.models import (
    IndexRetrievalFileRow,
    RetrievalGenerationRow,
    RetrievalOperationRow,
    RetrievalSourceRow,
)

INDEX_POLICY_VERSION = "index-policy-v1"
EXTRACTOR_PROFILE_VERSION = "extractor-profile-v1"
PARSER_PROFILE_VERSION = "parser-profile-v1"


class IndexerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def extractor_profile_hash() -> str:
    return sha256_hex({"version": EXTRACTOR_PROFILE_VERSION, "extractor": EXTRACTOR_VERSION})


def parser_profile_hash() -> str:
    return sha256_hex({"version": PARSER_PROFILE_VERSION, "pythonAst": "ast-v1"})


def index_policy_hash() -> str:
    return sha256_hex({"version": INDEX_POLICY_VERSION, "secretPolicy": "secret-policy-v1"})


@dataclass
class FileIndexRecord:
    file_id: str
    path: str
    raw_hash: str
    extracted_hash: str | None
    encoding: str | None
    extractor_version: str | None
    status: str
    exclusion_reason: str | None = None
    text: str | None = None


@dataclass
class StagingManifest:
    operation_id: str
    source_id: str
    source_manifest_hash: str
    files: list[FileIndexRecord] = field(default_factory=list)
    eligible: int = 0
    scanned: int = 0
    indexed: int = 0
    excluded: int = 0
    complete: bool = False

    def coverage_payload(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "scanned": self.scanned,
            "indexed": self.indexed,
            "excluded": self.excluded,
            "complete": self.complete,
            "reasonDistribution": _reason_counts(self.files),
        }


def _reason_counts(files: list[FileIndexRecord]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in files:
        if f.exclusion_reason:
            counts[f.exclusion_reason] = counts.get(f.exclusion_reason, 0) + 1
    return counts


def safe_internal_name(file_id: str) -> str:
    # Internal materialization names are opaque file ids only — never relative paths.
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in file_id)
    return safe[:120] or "file"


def _safe_internal_name(file_id: str) -> str:
    return safe_internal_name(file_id)


def resolve_materialization_root(materialization_ref: str | None) -> Path | None:
    if not materialization_ref:
        return None
    raw = str(materialization_ref)
    if raw.startswith("pinned:"):
        raw = raw.split(":", 1)[1]
    path = Path(raw)
    return path if path.is_dir() else None


def load_materialized_files_for_generation(
    session: Any,
    *,
    generation_id: str,
    materialization_ref: str | None,
) -> list[Any]:
    """Load indexed text paths from a published generation for formal search."""
    from agentforge.retrieval.queries import MaterializedFile

    root = resolve_materialization_root(materialization_ref)
    if root is None:
        return []
    text_dir = root / "text"
    if not text_dir.is_dir():
        return []
    rows = session.scalars(
        select(IndexRetrievalFileRow).where(
            IndexRetrievalFileRow.generation_id == generation_id,
            IndexRetrievalFileRow.status == "indexed",
        )
    ).all()
    out: list[MaterializedFile] = []
    for row in rows:
        internal = text_dir / safe_internal_name(row.file_id)
        if not internal.is_file():
            continue
        out.append(
            MaterializedFile(
                file_id=row.file_id,
                relative_path=row.path,
                content_hash=row.extracted_hash or row.raw_hash,
                internal_path=internal,
            )
        )
    return out


class IndexStaging:
    """Isolated build directory. Readers never see this until publish.

    Staging path includes claim_token so two workers never share/delete each
    other's directories (R08).
    """

    def __init__(self, root: Path, operation_id: str, *, claim_token: str) -> None:
        self.operation_id = operation_id
        self.claim_token = claim_token
        safe_token = "".join(c if c.isalnum() or c in "-_" else "_" for c in claim_token)[:64]
        self.root = root / f"staging_{operation_id}_{safe_token}"
        self.text_dir = self.root / "text"
        self.meta_path = self.root / "manifest.json"

    def prepare(self) -> None:
        # Only remove this claim's directory — never another worker's staging.
        if self.root.exists():
            shutil.rmtree(self.root)
        self.text_dir.mkdir(parents=True, exist_ok=False)

    def write_text(self, file_id: str, text: str) -> Path:
        path = self.text_dir / _safe_internal_name(file_id)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def write_manifest(self, manifest: StagingManifest) -> None:
        payload = {
            "operationId": manifest.operation_id,
            "sourceId": manifest.source_id,
            "sourceManifestHash": manifest.source_manifest_hash,
            "complete": manifest.complete,
            "coverage": manifest.coverage_payload(),
            "files": [
                {
                    "fileId": f.file_id,
                    "path": f.path,
                    "rawHash": f.raw_hash,
                    "extractedHash": f.extracted_hash,
                    "encoding": f.encoding,
                    "extractorVersion": f.extractor_version,
                    "status": f.status,
                    "exclusionReason": f.exclusion_reason,
                }
                for f in manifest.files
            ],
        }
        self.meta_path.write_text(
            json.dumps(payload, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )

    def load_manifest(self) -> StagingManifest:
        raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
        files = [
            FileIndexRecord(
                file_id=f["fileId"],
                path=f["path"],
                raw_hash=f["rawHash"],
                extracted_hash=f.get("extractedHash"),
                encoding=f.get("encoding"),
                extractor_version=f.get("extractorVersion"),
                status=f["status"],
                exclusion_reason=f.get("exclusionReason"),
            )
            for f in raw["files"]
        ]
        cov = raw.get("coverage") or {}
        return StagingManifest(
            operation_id=raw["operationId"],
            source_id=raw["sourceId"],
            source_manifest_hash=raw["sourceManifestHash"],
            files=files,
            eligible=int(cov.get("eligible", 0)),
            scanned=int(cov.get("scanned", 0)),
            indexed=int(cov.get("indexed", 0)),
            excluded=int(cov.get("excluded", 0)),
            complete=bool(raw.get("complete")),
        )

    def promote_to(self, generation_id: str, generations_root: Path) -> Path:
        dest = generations_root / generation_id
        if dest.exists():
            raise IndexerError("materialization_exists", str(dest))
        generations_root.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.root), str(dest))
        return dest

    def abandon(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)


def _is_pptx_entry(entry: Any) -> bool:
    path = str(getattr(entry, "relative_path", "") or "").casefold()
    media = str(getattr(entry, "media_type", "") or "").casefold()
    return path.endswith(".pptx") or "presentationml" in media or media.endswith("pptx")


def build_staging_from_descriptor(
    *,
    operation_id: str,
    source_id: str,
    descriptor: FixedSourceDescriptor,
    store: Any,
    staging_root: Path,
    claim_token: str,
) -> tuple[IndexStaging, StagingManifest]:
    """Transaction-outside build: read objects, exclude secrets, extract text/PPTX."""
    from agentforge.retrieval.extracts import extract_pptx_text_notes

    staging = IndexStaging(staging_root, operation_id, claim_token=claim_token)
    staging.prepare()
    manifest = StagingManifest(
        operation_id=operation_id,
        source_id=source_id,
        source_manifest_hash=descriptor.manifest_hash,
        eligible=len(descriptor.files),
    )
    for entry in descriptor.files:
        manifest.scanned += 1
        try:
            raw = bytes(store.get_bytes(entry.content_hash))
        except Exception as exc:  # noqa: BLE001
            manifest.excluded += 1
            manifest.files.append(
                FileIndexRecord(
                    file_id=entry.file_id,
                    path=entry.relative_path,
                    raw_hash=entry.content_hash,
                    extracted_hash=None,
                    encoding=None,
                    extractor_version=None,
                    status="excluded",
                    exclusion_reason="corrupt_object",
                )
            )
            _ = exc
            continue

        pptx = _is_pptx_entry(entry)
        # PPTX is a ZIP (contains NUL) — path/secret checks only; structure extract next (R06).
        decision = apply_index_exclusion(
            entry.relative_path,
            size=len(raw),
            media_type=entry.media_type,
            content=None if pptx else raw,
        )
        if decision.excluded:
            manifest.excluded += 1
            manifest.files.append(
                FileIndexRecord(
                    file_id=entry.file_id,
                    path=entry.relative_path,
                    raw_hash=entry.content_hash,
                    extracted_hash=None,
                    encoding=None,
                    extractor_version=None,
                    status="excluded",
                    exclusion_reason=decision.reason_code,
                )
            )
            continue

        if pptx:
            extract = extract_pptx_text_notes(raw)
            ok = extract.quality in {"complete", "text_only", "partial"}
        else:
            extract = decode_text_profile(raw)
            ok = extract.quality == "complete"
        if not ok:
            manifest.excluded += 1
            manifest.files.append(
                FileIndexRecord(
                    file_id=entry.file_id,
                    path=entry.relative_path,
                    raw_hash=entry.content_hash,
                    extracted_hash=None,
                    encoding=extract.encoding,
                    extractor_version=extract.extractor_version,
                    status="excluded",
                    exclusion_reason=extract.reason_code or "extract_failed",
                )
            )
            continue

        staging.write_text(entry.file_id, extract.text)
        manifest.indexed += 1
        manifest.files.append(
            FileIndexRecord(
                file_id=entry.file_id,
                path=entry.relative_path,
                raw_hash=entry.content_hash,
                extracted_hash=extract.text_hash,
                encoding=extract.encoding,
                extractor_version=extract.extractor_version,
                status="indexed",
                text=extract.text,
            )
        )

    # Complete only when every eligible file was scanned (even if some excluded).
    manifest.complete = manifest.scanned == manifest.eligible
    staging.write_manifest(manifest)
    return staging, manifest


def publish_index_generation(
    session: Any,
    *,
    operation_id: str,
    claim_token: str,
    staging: IndexStaging,
    generations_root: Path,
    expected_source_manifest_hash: str | None = None,
) -> RetrievalGenerationRow:
    """Atomic publish: refuse ready if staging incomplete; then commit + promote."""
    manifest = staging.load_manifest()
    if not manifest.complete:
        # Persist partial for diagnosis but do not mark ready.
        generation = commit_generation(
            session,
            operation_id=operation_id,
            claim_token=claim_token,
            source_manifest_hash=manifest.source_manifest_hash,
            extractor_profile_hash=extractor_profile_hash(),
            parser_profile_hash=parser_profile_hash(),
            index_policy_hash=index_policy_hash(),
            status="partial",
            coverage_ref=None,
            materialization_ref=None,
        )
        staging.abandon()
        return generation

    if (
        expected_source_manifest_hash is not None
        and expected_source_manifest_hash != manifest.source_manifest_hash
    ):
        raise IndexerError("source_manifest_changed", "source changed during index build")

    op = session.get(RetrievalOperationRow, operation_id)
    if op is None:
        raise IndexerError("operation_not_found", operation_id)
    source = session.get(RetrievalSourceRow, op.source_id)
    if source is None:
        raise IndexerError("source_not_found", op.source_id)
    if source.manifest_hash != manifest.source_manifest_hash:
        raise IndexerError("source_manifest_mismatch", "live source no longer matches staging")

    coverage_digest = sha256_hex(manifest.coverage_payload())
    generation = commit_generation(
        session,
        operation_id=operation_id,
        claim_token=claim_token,
        source_manifest_hash=manifest.source_manifest_hash,
        extractor_profile_hash=extractor_profile_hash(),
        parser_profile_hash=parser_profile_hash(),
        index_policy_hash=index_policy_hash(),
        status="ready",
        coverage_ref=coverage_digest,
        materialization_ref=None,
    )

    dest = staging.promote_to(generation.id, generations_root)
    generation.materialization_ref = str(dest)

    for f in manifest.files:
        session.add(
            IndexRetrievalFileRow(
                generation_id=generation.id,
                file_id=f.file_id,
                path=f.path,
                raw_hash=f.raw_hash,
                extracted_hash=f.extracted_hash,
                encoding=f.encoding,
                extractor_version=f.extractor_version,
                status=f.status,
                exclusion_reason=f.exclusion_reason,
            )
        )
    return generation


def process_index_operation(
    session: Any,
    *,
    operation_id: str,
    claim_token: str | None = None,
    descriptor: FixedSourceDescriptor,
    store: Any,
    staging_root: Path,
    generations_root: Path,
) -> RetrievalGenerationRow:
    """Claim → build outside semantics (caller supplies descriptor/store) → publish."""
    token = claim_token or f"claim_{uuid4().hex}"
    try:
        claim_operation(session, operation_id=operation_id, claim_token=token)
    except RetrievalRepositoryError as exc:
        raise IndexerError(exc.code, exc.message) from exc

    try:
        staging, _manifest = build_staging_from_descriptor(
            operation_id=operation_id,
            source_id=descriptor.source_ref,
            descriptor=descriptor,
            store=store,
            staging_root=staging_root,
            claim_token=token,
        )
    except SourceAdapterError as exc:
        raise IndexerError(exc.code, exc.message) from exc
    except Exception as exc:  # noqa: BLE001
        # Failed mid-build: do not publish ready.
        try:
            op = session.get(RetrievalOperationRow, operation_id)
            if op is not None and op.claim_token == token:
                op.status = "failed"
                op.error_code = "build_failed"
        except Exception:  # noqa: BLE001
            pass
        raise IndexerError("build_failed", str(exc)) from exc

    return publish_index_generation(
        session,
        operation_id=operation_id,
        claim_token=token,
        staging=staging,
        generations_root=generations_root,
        expected_source_manifest_hash=descriptor.manifest_hash,
    )


def staging_digest(manifest: StagingManifest) -> str:
    return hashlib.sha256(
        json.dumps(manifest.coverage_payload(), sort_keys=True).encode()
    ).hexdigest()


def plan_incremental_reuse(
    *,
    old_files: list[Any],
    new_files: list[Any],
    previous_extractor_version: str,
    current_extractor_version: str,
    previous_policy_hash: str,
    current_policy_hash: str,
    secret_policy_tightened: bool = False,
) -> list[Any]:
    """Bridge to invalidation.reuse_unchanged_extraction for indexer callers."""
    from agentforge.retrieval.invalidation import (
        diff_source_manifests,
        reuse_unchanged_extraction,
    )

    diff = diff_source_manifests(
        old_files,
        new_files,
        extractor_version=current_extractor_version,
        policy_hash=current_policy_hash,
    )
    return reuse_unchanged_extraction(
        diff,
        previous_extractor_version=previous_extractor_version,
        current_extractor_version=current_extractor_version,
        previous_policy_hash=previous_policy_hash,
        current_policy_hash=current_policy_hash,
        secret_policy_tightened=secret_policy_tightened,
    )
