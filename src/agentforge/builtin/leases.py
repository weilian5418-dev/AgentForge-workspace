"""Builtin session lease claim / fence (D17-10)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from agentforge.storage.models import BuiltinSessionLeaseRow, BuiltinSessionRow


class BuiltinLeaseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SessionFence:
    session_id: str
    epoch: int
    owner: str
    cas_version: int


def claim_session_slice(
    session: Session,
    *,
    session_id: str,
    owner: str,
    ttl_seconds: int = 60,
    now: datetime | None = None,
) -> SessionFence:
    """CAS claim: only the updater with rowcount=1 may proceed."""
    when = now or datetime.now(UTC)
    expires = when + timedelta(seconds=ttl_seconds)
    lease = session.get(BuiltinSessionLeaseRow, session_id)
    if lease is None:
        lease = BuiltinSessionLeaseRow(
            session_id=session_id,
            owner=None,
            epoch=0,
            cas_version=1,
            expires_at=None,
        )
        session.add(lease)
        session.flush()

    expired = lease.expires_at is None or lease.expires_at <= when
    can_steal = lease.owner is None or expired
    if not can_steal and lease.owner != owner:
        raise BuiltinLeaseError("LEASE_HELD", f"session leased by {lease.owner}")

    prev_cas = lease.cas_version
    new_epoch = lease.epoch + 1 if (lease.owner != owner or expired) else lease.epoch
    result = session.execute(
        update(BuiltinSessionLeaseRow)
        .where(
            BuiltinSessionLeaseRow.session_id == session_id,
            BuiltinSessionLeaseRow.cas_version == prev_cas,
        )
        .values(
            owner=owner,
            epoch=new_epoch,
            expires_at=expires,
            cas_version=prev_cas + 1,
            updated_at=when,
        )
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        session.expire(lease)
        raise BuiltinLeaseError("LEASE_CAS_FAILED", "lost lease race")
    session.flush()
    # Mirror epoch onto session row for inspection.
    brow = session.get(BuiltinSessionRow, session_id)
    if brow is not None:
        brow.worker_epoch = new_epoch
        brow.updated_at = when
        session.flush()
    return SessionFence(
        session_id=session_id,
        epoch=new_epoch,
        owner=owner,
        cas_version=prev_cas + 1,
    )


def assert_session_fence(
    session: Session,
    fence: SessionFence,
    *,
    now: datetime | None = None,
) -> None:
    when = now or datetime.now(UTC)
    lease = session.get(BuiltinSessionLeaseRow, fence.session_id)
    if lease is None:
        raise BuiltinLeaseError("LEASE_MISSING", "lease row missing")
    if lease.owner != fence.owner or lease.epoch != fence.epoch:
        raise BuiltinLeaseError("FENCE_LOST", "session fence mismatch")
    if lease.expires_at is not None and lease.expires_at <= when:
        raise BuiltinLeaseError("LEASE_EXPIRED", "session lease expired")


def release_session_lease(
    session: Session,
    fence: SessionFence,
    *,
    now: datetime | None = None,
) -> None:
    when = now or datetime.now(UTC)
    result = session.execute(
        update(BuiltinSessionLeaseRow)
        .where(
            BuiltinSessionLeaseRow.session_id == fence.session_id,
            BuiltinSessionLeaseRow.owner == fence.owner,
            BuiltinSessionLeaseRow.epoch == fence.epoch,
        )
        .values(owner=None, expires_at=when, updated_at=when)
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise BuiltinLeaseError("RELEASE_FAILED", "could not release lease for fence")
    session.flush()
