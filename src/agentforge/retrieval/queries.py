"""Authorized path/literal search entrypoints (D14-07)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from agentforge.contracts.retrieval import (
    CoverageSummary,
    EffectiveReadScope,
    RetrievalSearchRequest,
    SearchHit,
    SearchResult,
    SliceRange,
    SourceFileEntry,
)
from agentforge.retrieval.ranking import rank_authorized_hits
from agentforge.retrieval.rg_backend import (
    QUERY_PROFILE_VERSION,
    RgBackendError,
    run_literal_query,
)
from agentforge.retrieval.scopes import ScopeError, authorize_search_scope, path_in_scopes
from agentforge.retrieval.slices import SliceDescriptor, issue_slice_ref


class QueryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class MaterializedFile:
    file_id: str
    relative_path: str
    content_hash: str
    internal_path: Path


def search_paths(
    *,
    scope: EffectiveReadScope,
    files: list[SourceFileEntry] | list[MaterializedFile],
    query: str,
    limit: int = 10,
) -> SearchResult:
    """Path search over authorized manifest entries only — never host filesystem walk."""
    q = query.strip().replace("\\", "/")
    if not q:
        raise QueryError("empty_query", "path query must not be empty")

    authorized: list[tuple[str, str, str]] = []  # path, file_id, hash
    for entry in files:
        if isinstance(entry, MaterializedFile):
            path, file_id, content_hash = entry.relative_path, entry.file_id, entry.content_hash
        else:
            path, file_id, content_hash = entry.relative_path, entry.file_id, entry.content_hash
        if not path_in_scopes(path, scope.scopes):
            continue
        authorized.append((path, file_id, content_hash))

    hits: list[SearchHit] = []
    q_base = PurePosixPath(q).name
    for path, file_id, content_hash in authorized:
        base = PurePosixPath(path).name
        matched = False
        if path == q or path.casefold() == q.casefold():
            matched = True
        elif base == q_base or base.casefold() == q_base.casefold():
            matched = True
        elif q.endswith("/") and (path == q.rstrip("/") or path.startswith(q)):
            # Directory-style query still uses component rules via path_in_scopes already.
            parts_q = tuple(PurePosixPath(q.rstrip("/")).parts)
            parts_p = PurePosixPath(path).parts
            if parts_p[: len(parts_q)] == parts_q:
                matched = True
        if not matched:
            continue
        byte_range = SliceRange(unit="byte", start=0, end=0)
        source_id = (
            scope.allowed_source_snapshot_ids[0]
            if scope.allowed_source_snapshot_ids
            else "rss_unknown"
        )
        slice_ref = issue_slice_ref(
            SliceDescriptor(
                schema_version="1",
                source_snapshot_id=source_id,
                source_binding_hash=scope.scope_hash,
                file_id=file_id,
                relative_path=path,
                content_hash=content_hash,
                range=byte_range,
                extractor_version="path-v1",
            )
        )
        hits.append(
            SearchHit(
                slice_ref=slice_ref,
                file_id=file_id,
                relative_path=path,
                content_hash=content_hash,
                range=byte_range,
                preview=path,
                preview_hash=hashlib.sha256(path.encode()).hexdigest(),
                score_explanation=None,
            )
        )

    ranked = rank_authorized_hits(hits, query=q, limit=limit)
    return SearchResult(
        source_snapshot_id=scope.allowed_source_snapshot_ids[0]
        if scope.allowed_source_snapshot_ids
        else "rss_unknown",
        generation_id=None,
        query_profile_version="path-v1",
        mode="path",
        hits=ranked,
        coverage=CoverageSummary(
            quality="complete",
            scanned_files=len(authorized),
            matched_files=len(ranked),
            truncated=False,
            evidence_status="not_verified",
        ),
        authorized_hit_count=len(ranked),
    )


def _map_internal_to_file(
    internal: str,
    files: list[MaterializedFile],
) -> MaterializedFile | None:
    name = Path(internal).name
    for f in files:
        if f.internal_path.name == name or str(f.internal_path) == internal:
            return f
        if f.internal_path.as_posix().endswith(internal.replace("\\", "/")):
            return f
    return None


def run_authorized_literal_search(
    *,
    scope: EffectiveReadScope,
    request: RetrievalSearchRequest,
    files: list[MaterializedFile],
    rg_path: Path | None = None,
) -> SearchResult:
    """Authorize first, then rg only on approved internal text paths."""
    try:
        authorize_search_scope(
            scope,
            source_snapshot_id=request.source_snapshot_id,
            path_filter=list(request.path_filter) or None,
        )
    except ScopeError as exc:
        raise QueryError(exc.code, exc.message) from exc

    filter_set = {str(p) for p in request.path_filter} if request.path_filter else None
    approved: list[MaterializedFile] = []
    for f in files:
        if not path_in_scopes(f.relative_path, scope.scopes):
            continue
        if filter_set is not None and f.relative_path not in filter_set:
            continue
        if not f.internal_path.is_file():
            continue
        approved.append(f)

    if not approved:
        return SearchResult(
            source_snapshot_id=request.source_snapshot_id,
            generation_id=None,
            query_profile_version=QUERY_PROFILE_VERSION,
            mode="literal",
            hits=[],
            coverage=CoverageSummary(
                quality="complete",
                scanned_files=0,
                matched_files=0,
                truncated=False,
                evidence_status="not_verified",
                reason_code="no_authorized_files",
            ),
            authorized_hit_count=0,
        )

    try:
        rg_result = run_literal_query(
            query=request.query,
            paths=[f.internal_path for f in approved],
            rg_path=rg_path,
            max_count=min(request.limit, 50),
            max_output_bytes=min(request.max_response_bytes * 32, 1_048_576),
        )
    except RgBackendError as exc:
        raise QueryError(exc.code, exc.message) from exc

    hits: list[SearchHit] = []
    response_bytes = 0
    for match in rg_result.matches:
        mat = _map_internal_to_file(match.internal_path, approved)
        if mat is None or not path_in_scopes(mat.relative_path, scope.scopes):
            # Drop anything we cannot map — never leak foreign paths.
            continue
        preview = match.line_text
        if preview is not None and len(preview) > 200:
            preview = preview[:200]
        preview_hash = (
            hashlib.sha256(preview.encode("utf-8")).hexdigest() if preview is not None else None
        )
        # rg absolute_offset is line start; submatch_* are offsets within the line (F06).
        line_start = match.absolute_offset if match.absolute_offset is not None else 0
        sub_start = match.submatch_start if match.submatch_start is not None else 0
        sub_end = match.submatch_end if match.submatch_end is not None else sub_start
        start = max(0, line_start + sub_start)
        end = max(start, line_start + sub_end)
        byte_range = SliceRange(
            unit="byte",
            start=start,
            end=end,
            start_line=match.line_number,
            end_line=match.line_number,
        )
        slice_ref = issue_slice_ref(
            SliceDescriptor(
                schema_version="1",
                source_snapshot_id=request.source_snapshot_id,
                source_binding_hash=scope.scope_hash,
                file_id=mat.file_id,
                relative_path=mat.relative_path,
                content_hash=mat.content_hash,
                range=byte_range,
                extractor_version=QUERY_PROFILE_VERSION,
            )
        )
        hit = SearchHit(
            slice_ref=slice_ref,
            file_id=mat.file_id,
            relative_path=mat.relative_path,
            content_hash=mat.content_hash,
            range=byte_range,
            preview=preview,
            preview_hash=preview_hash,
        )
        size = len((preview or "").encode("utf-8"))
        if response_bytes + size > request.max_response_bytes:
            rg_result.truncated = True
            break
        response_bytes += size
        hits.append(hit)

    ranked = rank_authorized_hits(hits, query=request.query, limit=request.limit)
    quality = "partial" if rg_result.truncated or rg_result.timed_out else "complete"
    reason = rg_result.error_code
    if rg_result.timed_out:
        reason = "timeout"
    elif rg_result.truncated:
        reason = "output_truncated"

    return SearchResult(
        source_snapshot_id=request.source_snapshot_id,
        generation_id=None,
        query_profile_version=QUERY_PROFILE_VERSION,
        mode="literal",
        hits=ranked,
        coverage=CoverageSummary(
            quality=quality,  # type: ignore[arg-type]
            scanned_files=len(approved),
            matched_files=len({h.file_id for h in ranked}),
            truncated=rg_result.truncated or rg_result.timed_out,
            evidence_status="not_verified",
            reason_code=reason,
        ),
        authorized_hit_count=len(ranked),
    )


def empty_denied_result(source_snapshot_id: str, mode: str = "literal") -> SearchResult:
    """Uniform response when caller is unauthorized — no hit counts of foreign files."""
    return SearchResult(
        source_snapshot_id=source_snapshot_id,
        generation_id=None,
        query_profile_version=QUERY_PROFILE_VERSION,
        mode=mode,  # type: ignore[arg-type]
        hits=[],
        coverage=CoverageSummary(
            quality="unavailable",
            reason_code="not_found_or_inaccessible",
            evidence_status="unavailable",
        ),
        authorized_hit_count=0,
    )
