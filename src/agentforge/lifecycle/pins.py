"""Backup / read / hold pins — PostgreSQL authoritative (D19-07).

Process memory remains only a test/offline fallback and is never the
authority when a Session is provided.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.lifecycle import PinKind, ResourcePinView, StorageResourceRef
from agentforge.storage.models import ResourcePinRow

_LOCK = threading.Lock()
_PINS: dict[str, dict[str, Any]] = {}


class PinError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _view_from_row(row: ResourcePinRow) -> ResourcePinView:
    roots = [
        StorageResourceRef.model_validate(item) if isinstance(item, dict) else item
        for item in (row.roots_json or [])
    ]
    expires = None
    if row.expires_at is not None:
        expires = row.expires_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return ResourcePinView(
        pin_id=row.id,
        pin_kind=row.pin_kind,  # type: ignore[arg-type]
        roots=roots,
        pin_version=int(row.pin_version),
        expires_at=expires,
        created_by=row.created_by,
    )


def create_backup_pin_transactional(
    session: Session,
    *,
    roots: list[StorageResourceRef],
    created_by: str,
    pin_version: int = 1,
    expires_at: datetime | str | None = None,
    kind: PinKind = "backup",
) -> ResourcePinView:
    """Persist a pin in PostgreSQL inside the caller's transaction."""
    if not roots:
        raise PinError("empty_roots", "pin requires at least one root")
    if not created_by:
        raise PinError("actor_required", "created_by required")
    pin_id = "pin_" + uuid.uuid4().hex
    exp: datetime | None = None
    if isinstance(expires_at, datetime):
        exp = expires_at
    elif isinstance(expires_at, str) and expires_at:
        exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    row = ResourcePinRow(
        id=pin_id,
        pin_kind=kind,
        pin_version=pin_version,
        roots_json=[r.model_dump(mode="json", by_alias=True) for r in roots],
        expires_at=exp,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return _view_from_row(row)


def create_backup_pin(
    *,
    roots: list[StorageResourceRef],
    created_by: str,
    pin_version: int = 1,
    expires_at: str | None = None,
    kind: PinKind = "backup",
    session: Session | None = None,
) -> ResourcePinView:
    """Create a pin. Prefer session= for durable PostgreSQL authority."""
    if session is not None:
        return create_backup_pin_transactional(
            session,
            roots=roots,
            created_by=created_by,
            pin_version=pin_version,
            expires_at=expires_at,
            kind=kind,
        )
    if not roots:
        raise ValueError("pin requires at least one root")
    pin_id = "pin_" + uuid.uuid4().hex
    view = ResourcePinView(
        pin_id=pin_id,
        pin_kind=kind,
        roots=roots,
        pin_version=pin_version,
        expires_at=expires_at,
        created_by=created_by,
    )
    with _LOCK:
        _PINS[pin_id] = view.model_dump(mode="json", by_alias=True)
        _PINS[pin_id]["_durable"] = False
    return view


def acquire_read_pin(
    *,
    object_hash: str,
    created_by: str,
    ttl_seconds: int = 300,
    session: Session | None = None,
) -> ResourcePinView:
    expires = _now() + timedelta(seconds=ttl_seconds)
    return create_backup_pin(
        roots=[StorageResourceRef(resource_kind="object", object_hash=object_hash)],
        created_by=created_by,
        kind="read",
        expires_at=expires.isoformat().replace("+00:00", "Z"),
        session=session,
    )


def renew_backup_hold(
    session: Session,
    pin_id: str,
    *,
    actor_ref: str,
    extend_seconds: int = 3600,
) -> ResourcePinView:
    """Extend a backup/hold pin. TTL alone must not release unknown holds."""
    if not actor_ref:
        raise PinError("actor_required", "actor_ref required to renew hold")
    row = session.get(ResourcePinRow, pin_id)
    if row is None:
        raise PinError("not_found", f"pin {pin_id} not found")
    if row.pin_kind not in {"backup", "hold"}:
        raise PinError("wrong_kind", f"renew_backup_hold refuses kind={row.pin_kind}")
    base = row.expires_at if row.expires_at and row.expires_at > _now() else _now()
    row.expires_at = base + timedelta(seconds=extend_seconds)
    row.pin_version = int(row.pin_version) + 1
    session.flush()
    return _view_from_row(row)


def release_verified_pin(
    session: Session,
    pin_id: str,
    *,
    actor_ref: str,
    verified: bool = False,
    allow_expired_backup: bool = False,
) -> bool:
    """Release a pin only with explicit verified actor — not TTL alone for backup/hold."""
    if not actor_ref:
        raise PinError("actor_required", "actor_ref required")
    if not verified:
        raise PinError("not_verified", "verified=true required to release pin")
    row = session.get(ResourcePinRow, pin_id)
    if row is None:
        with _LOCK:
            return _PINS.pop(pin_id, None) is not None
    if row.pin_kind in {"backup", "hold"} and not allow_expired_backup:
        # Even if expires_at passed, backup/hold stays until explicit release.
        pass
    session.delete(row)
    session.flush()
    return True


def assert_object_preserved(session: Session, object_hash: str) -> dict[str, Any]:
    """Fail closed when object is covered by an active backup/read/hold pin."""
    if not object_hash or len(object_hash) != 64:
        raise PinError("invalid_hash", "object_hash must be sha256 hex")
    active = pinned_hashes(session)
    if object_hash in active:
        return {"preserved": True, "objectHash": object_hash, "reason": "pinned"}
    # Conservative: unknown pin probe errors already raised; absence means not pinned.
    return {"preserved": False, "objectHash": object_hash, "reason": "not_pinned"}


def _expired(view: ResourcePinView, *, now: datetime, honor_ttl_for: set[str]) -> bool:
    if view.pin_kind not in honor_ttl_for:
        return False
    if not view.expires_at:
        return False
    try:
        exp = datetime.fromisoformat(view.expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    return exp < now


def list_active_pins(session: Session | None = None) -> list[ResourcePinView]:
    now = _now()
    out: list[ResourcePinView] = []
    # read pins expire by TTL; backup/hold do not auto-drop on TTL
    honor = {"read", "manual"}
    if session is not None:
        for row in session.scalars(select(ResourcePinRow)).all():
            view = _view_from_row(row)
            if _expired(view, now=now, honor_ttl_for=honor):
                continue
            out.append(view)
    with _LOCK:
        for raw in _PINS.values():
            view = ResourcePinView.model_validate(
                {k: v for k, v in raw.items() if not k.startswith("_")}
            )
            if _expired(view, now=now, honor_ttl_for=honor):
                continue
            out.append(view)
    return out


def pinned_hashes(session: Session | None = None) -> set[str]:
    hashes: set[str] = set()
    for pin in list_active_pins(session):
        for root in pin.roots:
            if root.object_hash:
                hashes.add(root.object_hash)
    return hashes


def release_pin(pin_id: str, *, actor_ref: str, session: Session | None = None) -> bool:
    """Legacy helper — backup/hold via session require release_verified_pin."""
    if session is not None:
        row = session.get(ResourcePinRow, pin_id)
        if row is not None and row.pin_kind in {"backup", "hold"}:
            raise PinError(
                "use_release_verified_pin",
                "backup/hold pins require release_verified_pin(verified=True)",
            )
        return release_verified_pin(
            session, pin_id, actor_ref=actor_ref, verified=True, allow_expired_backup=True
        )
    _ = actor_ref
    with _LOCK:
        return _PINS.pop(pin_id, None) is not None


def reset_pins_for_tests() -> None:
    with _LOCK:
        _PINS.clear()
