"""Persistence helpers for evidence bundles (D18-06)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


def get_bundle_by_export_id(session: Session, export_id: str) -> Any | None:
    from agentforge.storage import models as storage_models

    row_cls = getattr(storage_models, "EvidenceBundleRow", None)
    if row_cls is None:
        return None
    return session.scalar(select(row_cls).where(row_cls.export_id == export_id))
