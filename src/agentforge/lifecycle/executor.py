"""Concurrent-safe cleanup executor (D18-17).

dry_run / preview must never write gc_marked_at. Physical delete requires complete
reference coverage and CAS re-check under pin/live refs.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.lifecycle import CleanupOperationView, CleanupPreviewView
from agentforge.lifecycle.pins import pinned_hashes
from agentforge.lifecycle.planner import approve_cleanup
from agentforge.lifecycle.references import (
    DEFAULT_REFERENCE_REGISTRY,
    ReferenceProviderRegistry,
)
from agentforge.storage.models import ContentObjectRow


def _now() -> datetime:
    return datetime.now(UTC)


class ArtifactStoreProtocol:
    def delete(self, content_hash: str) -> None: ...


def mark_candidates(
    session: Session,
    *,
    hashes: list[str],
    dry_run: bool,
) -> list[str]:
    """Mark only when dry_run is False. Preview paths must call with dry_run=True → no writes."""
    if dry_run:
        return list(hashes)
    marked: list[str] = []
    now = _now()
    for h in hashes:
        obj = session.get(ContentObjectRow, h)
        if obj is None:
            continue
        if obj.gc_marked_at is None:
            obj.gc_marked_at = now
            marked.append(h)
    session.flush()
    return marked


def claim_delete(
    session: Session,
    *,
    content_hash: str,
    live_refs: set[str],
    pin_refs: set[str],
) -> ContentObjectRow | None:
    obj = session.get(ContentObjectRow, content_hash)
    if obj is None:
        return None
    if content_hash in live_refs or content_hash in pin_refs:
        obj.gc_marked_at = None
        return None
    if obj.gc_protect_until and obj.gc_protect_until > _now():
        return None
    # Tombstone / claim: keep row until IO completes.
    return obj


def perform_owned_delete(
    store: Any,
    content_hash: str,
) -> dict[str, Any]:
    store.delete(content_hash)
    return {"contentHash": content_hash, "io": "deleted", "receipt": uuid.uuid4().hex}


def finalize_delete(session: Session, obj: ContentObjectRow) -> None:
    session.delete(obj)
    session.flush()


def recover_partial_cleanup(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "items": items,
        "complete": all(i.get("status") == "deleted" for i in items),
        "note": "per-object recovery — never claim all deleted on partial success",
    }


def safe_gc(
    session: Session,
    store: Any,
    *,
    dry_run: bool,
    grace_seconds: int = 3600,
    registry: ReferenceProviderRegistry | None = None,
    physical_delete_allowed: bool = False,
) -> dict[str, Any]:
    """Replacement semantics for ArtifactBusService.gc with dry_run safety."""
    registry = registry or DEFAULT_REFERENCE_REGISTRY
    live, coverage, gaps = registry.collect_live_roots(session)
    pins = pinned_hashes(session)
    if coverage != "complete":
        physical_delete_allowed = False

    marked: list[str] = []
    deleted: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, Any]] = []
    now = _now()
    grace = timedelta(seconds=grace_seconds)

    objects = list(session.scalars(select(ContentObjectRow)).all())
    for obj in objects:
        h = obj.content_hash
        if h in live or h in pins:
            skipped.append(h)
            continue
        if obj.gc_protect_until and obj.gc_protect_until > now:
            skipped.append(h)
            continue

        if dry_run:
            # Pure preview of what would be marked/deleted — NO gc_marked_at writes.
            if obj.gc_marked_at is None:
                marked.append(h)
            elif obj.gc_marked_at + grace <= now and physical_delete_allowed:
                marked.append(h)
            else:
                skipped.append(h)
            continue

        # Mutating path
        if obj.gc_marked_at is None:
            obj.gc_marked_at = now
            marked.append(h)
            continue
        if obj.gc_marked_at + grace > now:
            skipped.append(h)
            continue
        # Re-collect live refs before delete (publish race).
        live2, coverage2, _ = registry.collect_live_roots(session)
        pins2 = pinned_hashes(session)
        if coverage2 != "complete" or not physical_delete_allowed:
            skipped.append(h)
            continue
        claimed = claim_delete(session, content_hash=h, live_refs=live2, pin_refs=pins2)
        if claimed is None:
            skipped.append(h)
            continue
        try:
            perform_owned_delete(store, h)
            finalize_delete(session, claimed)
            deleted.append(h)
        except Exception as exc:  # noqa: BLE001
            failed.append({"contentHash": h, "error": type(exc).__name__})

    session.flush()
    return {
        "marked": marked,
        "deleted": deleted,
        "skipped_protected": skipped,
        "failed": failed,
        "dry_run": dry_run,
        "referenceCoverage": coverage,
        "physicalDeleteAllowed": physical_delete_allowed and coverage == "complete",
        "gaps": gaps,
        "candidateStateMutated": not dry_run and bool(marked or deleted),
    }


def apply_approved_cleanup(
    session: Session,
    store: Any,
    preview: CleanupPreviewView,
    *,
    preview_hash: str,
    approve: bool,
    allow_physical_delete: bool,
    actor_ref: str,
    grace_seconds: int = 3600,
) -> CleanupOperationView:
    approval = approve_cleanup(
        preview,
        preview_hash=preview_hash,
        approve=approve,
        allow_physical_delete=allow_physical_delete,
        actor_ref=actor_ref,
    )
    op_id = "clop_" + uuid.uuid4().hex
    if not approval["allowPhysicalDelete"]:
        # Mark-only path still requires dry_run=False intentionally for mark,
        # but refuse physical delete.
        result = safe_gc(
            session,
            store,
            dry_run=False,
            grace_seconds=grace_seconds,
            physical_delete_allowed=False,
        )
        return CleanupOperationView(
            operation_id=op_id,
            status="completed",
            preview_id=preview.preview_id,
            preview_hash=preview.preview_hash,
            deleted=[],
            protected=result["skipped_protected"],
            failed=[],
            bytes_deleted=0,
            candidate_state_mutated=result["candidateStateMutated"],
            detail="marked_only_physical_forbidden",
        )
    result = safe_gc(
        session,
        store,
        dry_run=False,
        grace_seconds=grace_seconds,
        physical_delete_allowed=True,
    )
    status = "completed"
    if result["failed"] and result["deleted"]:
        status = "partial"
    elif result["failed"]:
        status = "failed"
    return CleanupOperationView(
        operation_id=op_id,
        status=status,  # type: ignore[arg-type]
        preview_id=preview.preview_id,
        preview_hash=preview.preview_hash,
        deleted=result["deleted"],
        protected=result["skipped_protected"],
        failed=result["failed"],
        bytes_deleted=0,
        candidate_state_mutated=result["candidateStateMutated"],
    )
