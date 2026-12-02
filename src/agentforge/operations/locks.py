"""Installation maintenance locks (D19-06)."""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from agentforge.core.config import Settings
from agentforge.runtime.instance import process_is_alive


class MaintenanceLockError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class MaintenanceLock:
    lock_id: str
    installation_id: str
    holder_pid: int
    acquired_at: str
    path: Path
    pg_conn: Any | None = None
    guard_handle: Any | None = None

    def release(self) -> None:
        if self.pg_conn is not None:
            try:
                self.pg_conn.execute("SELECT pg_advisory_unlock_all()")
            except Exception:
                pass
            finally:
                try:
                    self.pg_conn.close()
                except Exception:
                    pass
                self.pg_conn = None
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("lockId") == self.lock_id:
                    self.path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        finally:
            if self.guard_handle is not None:
                self.guard_handle.close()
                self.guard_handle = None


def _lock_path(settings: Settings) -> Path:
    return settings.runtime_dir / "maintenance.lock.json"


def acquire_maintenance_lock(
    settings: Settings,
    *,
    installation_id: str,
    database_url: str | None = None,
    stale_after_seconds: int = 3600,
) -> MaintenanceLock:
    """File lock + optional session-level PG advisory lock on a dedicated connection."""
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    guard = _acquire_guard(_lock_path(settings).with_suffix(".guard"))
    try:
        return _acquire_locked(
            settings,
            installation_id=installation_id,
            database_url=database_url,
            stale_after_seconds=stale_after_seconds,
            guard=guard,
        )
    except BaseException:
        guard.close()
        raise


def _acquire_guard(path: Path) -> Any:
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            if path.stat().st_size == 0:
                handle.write(b"\x00")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            posix_lock = cast(Any, fcntl)
            posix_lock.flock(handle.fileno(), posix_lock.LOCK_EX | posix_lock.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise MaintenanceLockError("lock_held", "maintenance file lock is held") from exc
    return handle


def _acquire_locked(
    settings: Settings,
    *,
    installation_id: str,
    database_url: str | None,
    stale_after_seconds: int,
    guard: Any,
) -> MaintenanceLock:
    path = _lock_path(settings)
    now = time.time()
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            age = now - float(existing.get("acquiredAtMonotonic", 0))
            pid = int(existing.get("holderPid", 0))
            alive = process_is_alive(pid)
            if alive and age < stale_after_seconds:
                raise MaintenanceLockError(
                    "lock_held",
                    f"maintenance lock held by pid={pid}",
                )
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    lock_id = "mlock_" + uuid.uuid4().hex
    payload = {
        "lockId": lock_id,
        "installationId": installation_id,
        "holderPid": os.getpid(),
        "acquiredAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "acquiredAtMonotonic": now,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)

    pg_conn = None
    # None → fall back to settings; "" explicitly skips PostgreSQL advisory lock.
    url = database_url
    if url is None and settings.database_url is not None:
        url = settings.database_url.get_secret_value()
    if url:
        try:
            import psycopg

            # Dedicated connection kept for session-level advisory lock across steps.
            pg_conn = psycopg.connect(
                url.replace("postgresql+psycopg://", "postgresql://", 1),
                autocommit=True,
                connect_timeout=10,
            )
            # Stable key from installation id
            # Python hash() is randomized per process and cannot coordinate workers.
            key = int.from_bytes(
                hashlib.sha256(installation_id.encode()).digest()[:8], "big", signed=True
            )
            row = pg_conn.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()
            if not row or not row[0]:
                pg_conn.close()
                path.unlink(missing_ok=True)
                raise MaintenanceLockError(
                    "pg_lock_held",
                    "postgresql advisory lock not acquired",
                )
        except MaintenanceLockError:
            raise
        except Exception as exc:  # noqa: BLE001
            if pg_conn is not None:
                pg_conn.close()
            if path.exists():
                path.unlink(missing_ok=True)
            raise MaintenanceLockError(
                "pg_lock_unavailable",
                f"could not take advisory lock: {type(exc).__name__}",
            ) from exc

    return MaintenanceLock(
        lock_id=lock_id,
        installation_id=installation_id,
        holder_pid=os.getpid(),
        acquired_at=str(payload["acquiredAt"]),
        path=path,
        pg_conn=pg_conn,
        guard_handle=guard,
    )
