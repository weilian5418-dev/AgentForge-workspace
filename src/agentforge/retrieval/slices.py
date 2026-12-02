"""Slice issue / normalize / authorized read protocol (D14-10)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from agentforge.contracts.retrieval import (
    CoverageSummary,
    EffectiveReadScope,
    RetrievedSlice,
    SliceRange,
)
from agentforge.driver.binding import sha256_hex
from agentforge.retrieval.exclude import apply_index_exclusion
from agentforge.retrieval.offsets import build_offset_map
from agentforge.retrieval.scopes import ScopeError, authorize_fragment_read

RANGE_NORMALIZATION_VERSION = "range-norm-v1"
DEFAULT_SLICE_BUDGET = 8 * 1024
MAX_SLICE_BUDGET = 32 * 1024


class SliceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SliceDescriptor:
    """Server-side descriptor encoded into opaque slice_ref — not a capability token."""

    schema_version: str
    source_snapshot_id: str
    source_binding_hash: str
    file_id: str
    relative_path: str
    content_hash: str
    range: SliceRange
    extractor_version: str
    generation_id: str | None = None


@dataclass(frozen=True)
class NeededRead:
    reason: str
    relative_path: str
    suggested_range: SliceRange | None
    source_snapshot_id: str


@dataclass(frozen=True)
class SliceReadResult:
    slice: RetrievedSlice
    truncated: bool
    actual_range: SliceRange
    needed_read: NeededRead | None
    historical_read_allowed: bool
    current_task_consumable: bool
    range_normalization_version: str = RANGE_NORMALIZATION_VERSION


def issue_slice_ref(descriptor: SliceDescriptor, *, store: Any | None = None) -> str:
    """Register descriptor and return opaque ref. Ref alone grants no authorization."""
    from agentforge.retrieval import slice_store

    payload = {
        "v": descriptor.schema_version,
        "sourceSnapshotId": descriptor.source_snapshot_id,
        "binding": descriptor.source_binding_hash,
        "fileId": descriptor.file_id,
        "path": descriptor.relative_path,
        "contentHash": descriptor.content_hash,
        "range": descriptor.range.model_dump(by_alias=True),
        "extractor": descriptor.extractor_version,
        "generationId": descriptor.generation_id,
    }
    digest = sha256_hex(payload)[:24]
    ref = f"slc_{digest}"
    # Allow stable re-issue of identical descriptors without new permission.
    slice_store.remember(ref, descriptor)
    if store is not None:
        slice_store.persist_to_store(store, ref, descriptor)
    return ref


def resolve_slice_ref(slice_ref: str, *, store: Any | None = None) -> SliceDescriptor:
    from agentforge.retrieval import slice_store

    if len(slice_ref) > 128 or not slice_ref.startswith("slc_"):
        raise SliceError("slice_ref_invalid", "malformed sliceRef")
    descriptor = slice_store.recall(slice_ref)
    if descriptor is None and store is not None:
        descriptor = slice_store.load_from_store(store, slice_ref)
    if descriptor is None:
        raise SliceError("slice_ref_unknown", "sliceRef not found or expired")
    return descriptor


def normalize_range(
    raw: bytes,
    requested: SliceRange,
    *,
    budget: int = DEFAULT_SLICE_BUDGET,
) -> tuple[SliceRange, bytes, bool]:
    """Normalize to byte range [start,end); refuse splitting UTF-8 codepoints."""
    if budget < 1 or budget > MAX_SLICE_BUDGET:
        raise SliceError("budget_invalid", f"budget must be 1..{MAX_SLICE_BUDGET}")

    unit = requested.unit
    start: int
    end: int

    if unit == "byte":
        start, end = requested.start, requested.end
        # Path-locator hits use [0,0). Never expand empty ranges to full object (R02).
        if end <= start:
            raise SliceError(
                "path_locator_only",
                "empty byte range is a path locator — issue an explicit content range before read",
            )
    elif unit == "line":
        if requested.start_line is None or requested.end_line is None:
            # Allow start/end as 1-based line numbers when line fields omitted.
            if requested.start >= 1 and requested.end >= requested.start:
                start_line, end_line = requested.start, requested.end
            else:
                raise SliceError("range_incomplete", "line range requires startLine/endLine")
        else:
            start_line, end_line = requested.start_line, requested.end_line
        try:
            offsets = build_offset_map(raw)
            start, end = offsets.byte_range_for_lines(start_line, end_line)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SliceError("range_invalid", str(exc)) from exc
    elif unit == "symbol":
        if not requested.symbol_key:
            raise SliceError("range_incomplete", "symbol range requires symbolKey")
        if requested.start_line is None or requested.end_line is None:
            raise SliceError("range_incomplete", "symbol range requires bound line span")
        try:
            offsets = build_offset_map(raw)
            start, end = offsets.byte_range_for_lines(requested.start_line, requested.end_line)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SliceError("range_invalid", str(exc)) from exc
    elif unit == "page":
        # Page unit maps via caller-supplied byte span already in start/end after locate.
        if requested.page_index is None:
            raise SliceError("range_incomplete", "page range requires pageIndex")
        start, end = requested.start, requested.end
        if end <= start:
            raise SliceError("range_invalid", "page byte span empty — locate before read")
    else:
        raise SliceError("range_unit_unsupported", f"unsupported unit={unit}")

    if start < 0 or end < start or end > len(raw):
        raise SliceError("range_out_of_bounds", "byte range outside object")

    # Do not split UTF-8 codepoints at edges.
    while start < len(raw) and (raw[start] & 0xC0) == 0x80:
        start += 1
    while end < len(raw) and (raw[end] & 0xC0) == 0x80:
        end += 1

    truncated = False
    if end - start > budget:
        end = start + budget
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:
            end -= 1
            if end <= start:
                break
        truncated = True

    fragment = raw[start:end]
    actual = SliceRange(
        unit="byte",
        start=start,
        end=end,
        start_line=requested.start_line,
        end_line=requested.end_line,
        page_index=requested.page_index,
        symbol_key=requested.symbol_key,
    )
    return actual, fragment, truncated


def make_needed_read(
    *,
    reason: str,
    relative_path: str,
    source_snapshot_id: str,
    after: SliceRange | None = None,
) -> NeededRead:
    suggested = None
    if after is not None and after.unit == "byte":
        suggested = SliceRange(unit="byte", start=after.end, end=after.end)
    return NeededRead(
        reason=reason,
        relative_path=relative_path,
        suggested_range=suggested,
        source_snapshot_id=source_snapshot_id,
    )


def read_slice(
    *,
    scope: EffectiveReadScope,
    slice_ref: str,
    store: Any,
    requested_limit: int = DEFAULT_SLICE_BUDGET,
    current_binding_hash: str | None = None,
    secret_policy_version: str | None = None,
) -> SliceReadResult:
    """Re-authorize, verify fixed content hash, return bounded fragment."""
    descriptor = resolve_slice_ref(slice_ref, store=store)
    try:
        authorize_fragment_read(
            scope,
            source_snapshot_id=descriptor.source_snapshot_id,
            relative_path=descriptor.relative_path,
            content_hash=descriptor.content_hash,
            expected_content_hash=descriptor.content_hash,
        )
    except ScopeError as exc:
        raise SliceError(exc.code, exc.message) from exc

    if current_binding_hash is not None and current_binding_hash != descriptor.source_binding_hash:
        raise SliceError(
            "stale_for_current_binding",
            "slice binding does not match current source binding",
        )

    policy = secret_policy_version or scope.secret_policy_version
    if policy != scope.secret_policy_version:
        raise SliceError("secret_policy_mismatch", "caller policy does not match scope")

    try:
        raw = bytes(store.get_bytes(descriptor.content_hash))
    except Exception as exc:  # noqa: BLE001
        raise SliceError("source_unavailable", "fixed object could not be read") from exc

    actual_hash = hashlib.sha256(raw).hexdigest()
    if actual_hash != descriptor.content_hash:
        raise SliceError("source_integrity_failed", "object bytes do not match contentHash")

    exclusion = apply_index_exclusion(
        descriptor.relative_path,
        size=len(raw),
        content=raw,
    )
    if exclusion.excluded:
        raise SliceError("secret_policy_denied", exclusion.reason_code or "excluded")

    actual_range, fragment, truncated = normalize_range(
        raw, descriptor.range, budget=min(requested_limit, MAX_SLICE_BUDGET)
    )
    try:
        text = fragment.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SliceError("utf8_boundary_error", "range splits or yields invalid UTF-8") from exc

    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    retrieved = RetrievedSlice(
        slice_ref=slice_ref,
        source_snapshot_id=descriptor.source_snapshot_id,
        source_binding_hash=descriptor.source_binding_hash,
        file_id=descriptor.file_id,
        content_hash=descriptor.content_hash,
        range=actual_range,
        text_hash=text_hash,
        extractor_version=descriptor.extractor_version,
        coverage=CoverageSummary(
            quality="partial" if truncated else "complete",
            truncated=truncated,
            evidence_status="not_verified",
        ),
        text=text,
    )
    needed = None
    if truncated:
        needed = make_needed_read(
            reason="budget_truncated",
            relative_path=descriptor.relative_path,
            source_snapshot_id=descriptor.source_snapshot_id,
            after=actual_range,
        )

    # Missing current binding means historical/locator read only — not task-consumable (R01).
    consumable = (
        current_binding_hash is not None and current_binding_hash == descriptor.source_binding_hash
    )
    return SliceReadResult(
        slice=retrieved,
        truncated=truncated,
        actual_range=actual_range,
        needed_read=needed,
        historical_read_allowed=True,
        current_task_consumable=consumable,
    )


def clear_slice_store() -> None:
    """Test helper."""
    from agentforge.retrieval import slice_store

    slice_store.clear_memory()


def dump_needed_read(needed: NeededRead) -> dict[str, Any]:
    return {
        "reason": needed.reason,
        "relativePath": needed.relative_path,
        "sourceSnapshotId": needed.source_snapshot_id,
        "suggestedRange": needed.suggested_range.model_dump(by_alias=True)
        if needed.suggested_range
        else None,
    }
