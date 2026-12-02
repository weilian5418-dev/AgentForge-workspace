"""Derived index retention — never delete authoritative source objects (D14-06)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import select

from agentforge.storage.models import (
    ContextDependencyRow,
    IndexRetrievalChunkRow,
    IndexRetrievalFileRow,
    IndexRetrievalSymbolRow,
    RetrievalGenerationRow,
)


class RetentionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def pin_generation(session: Any, *, generation_id: str, pin_ref: str) -> RetrievalGenerationRow:
    """Mark a generation as pinned via coverage_ref metadata convention.

    Pin prevents drop_derived_generation from removing the row while dependents exist.
    """
    row = session.get(RetrievalGenerationRow, generation_id)
    if row is None:
        raise RetentionError("generation_not_found", generation_id)
    if row.status not in {"ready", "partial"}:
        raise RetentionError("generation_not_pinnable", f"status={row.status}")
    # Store pin marker in coverage_ref if empty; otherwise leave materialization intact.
    marker = f"pin:{pin_ref}"
    if row.coverage_ref and row.coverage_ref.startswith("pin:"):
        row.coverage_ref = marker
    elif not row.coverage_ref:
        row.coverage_ref = marker
    else:
        # Preserve existing coverage; pin recorded as materialization sidecar prefix.
        if row.materialization_ref and not str(row.materialization_ref).startswith("pinned:"):
            row.materialization_ref = f"pinned:{row.materialization_ref}"
        elif not row.materialization_ref:
            row.materialization_ref = f"pinned:{pin_ref}"
    return row  # type: ignore[no-any-return]


def _has_dependents(session: Any, generation_id: str) -> bool:
    dep = session.scalars(
        select(ContextDependencyRow)
        .where(
            ContextDependencyRow.source_id == generation_id,
        )
        .limit(1)
    ).first()
    return dep is not None


def _is_pinned(row: RetrievalGenerationRow) -> bool:
    if row.coverage_ref and str(row.coverage_ref).startswith("pin:"):
        return True
    if row.materialization_ref and str(row.materialization_ref).startswith("pinned:"):
        return True
    return False


def drop_derived_generation(
    session: Any,
    *,
    generation_id: str,
    materialization_root: Path | None = None,
    force: bool = False,
) -> None:
    """Drop rebuildable index rows and optional staging dir. Never touches app content objects."""
    row = session.get(RetrievalGenerationRow, generation_id)
    if row is None:
        raise RetentionError("generation_not_found", generation_id)
    if _is_pinned(row) and not force:
        raise RetentionError("generation_pinned", "pinned generation cannot be dropped")
    if _has_dependents(session, generation_id) and not force:
        raise RetentionError(
            "generation_in_use",
            "context dependencies still reference this generation",
        )

    for model in (IndexRetrievalSymbolRow, IndexRetrievalChunkRow, IndexRetrievalFileRow):
        for item in session.scalars(
            select(model).where(model.generation_id == generation_id)
        ).all():
            session.delete(item)

    if materialization_root is not None:
        staging = materialization_root / generation_id
        if staging.is_dir():
            # Only delete under controlled root; refuse escaping paths.
            try:
                staging.resolve().relative_to(materialization_root.resolve())
            except ValueError as exc:
                raise RetentionError("unsafe_materialization_path", str(staging)) from exc
            shutil.rmtree(staging, ignore_errors=False)

    row.status = "dropped"
    row.completed_at = row.completed_at  # keep historical stamp
