"""Isolated restore planning and safe import (D19-12)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlparse

from agentforge.contracts.restore import RestorePlan
from agentforge.core.config import Settings
from agentforge.operations.gates import enter_maintenance_gate
from agentforge.operations.journal import append_journal_event


class RestoreError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _fingerprint_dsn(database_url: str) -> str:
    parsed = urlparse(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    _validate_target_url(database_url)
    host = parsed.hostname or "unknown"
    port = parsed.port or 5432
    db = unquote((parsed.path or "/").lstrip("/")) or "unknown"
    raw = f"{host}:{port}/{db}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _plan_hash(body: dict[str, Any]) -> str:
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


_BUSINESS_DB_NAMES = frozenset({"agentforge"})


def _database_name(database_url: str) -> str:
    parsed = urlparse(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    return unquote((parsed.path or "/").lstrip("/")) or "unknown"


def _validate_target_url(database_url: str) -> None:
    try:
        parsed = urlparse(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
        if (
            parsed.scheme not in {"postgresql", "postgres"}
            or not parsed.hostname
            or not parsed.path.strip("/")
        ):
            raise ValueError
        _ = parsed.port
        overrides = {"host", "hostaddr", "port", "dbname", "service", "servicefile", "options"}
        if parsed.fragment or any(k.lower() in overrides for k, _ in parse_qsl(parsed.query)):
            raise ValueError
    except ValueError:
        raise RestoreError(
            "invalid_target", "Expected a PostgreSQL URL without target overrides"
        ) from None


def verify_empty_restore_target(
    *,
    target_state_dir: Path,
    database_url: str | None = None,
    allow_nonempty_state: bool = False,
    empty_database_attested: bool = False,
) -> dict[str, Any]:
    """Refuse non-empty target state or existing business DB without explicit override."""
    blockers: list[str] = []
    target = target_state_dir.expanduser().resolve()
    if target.exists():
        runtime = target / "runtime"
        if runtime.exists() and any(runtime.iterdir()) and not allow_nonempty_state:
            blockers.append("target_state_not_empty")
        if (target / "runtime" / "installation_anchor.json").exists():
            blockers.append("target_already_has_installation_anchor")
    if database_url:
        _validate_target_url(database_url)
        db_name = _database_name(database_url)
        if db_name in _BUSINESS_DB_NAMES:
            blockers.append(f"business_database_refused:{db_name}")
        elif not empty_database_attested:
            # Never auto-probe live DBs here; require caller to assert empty.
            blockers.append("database_emptiness_unverified — pass explicit empty attestation")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "target": str(target),
        "note": "default restore target must be new empty DB/state/port",
    }


def _reject_unsafe_archive_path(archive_path: Path, *, unpack_root: Path) -> None:
    if archive_path.is_symlink():
        raise RestoreError("symlink_rejected", str(archive_path))
    resolved = archive_path.expanduser().resolve()
    if not resolved.is_file():
        raise RestoreError("archive_missing", str(resolved))
    # Reject ADS-like suffixes on Windows and symlink escapes
    name = resolved.name
    if ":" in name and not (len(name) >= 2 and name[1] == ":"):
        # filename:stream ADS pattern
        raise RestoreError("ads_path_rejected", name)
    if resolved.is_symlink():
        raise RestoreError("symlink_rejected", str(resolved))
    try:
        resolved.relative_to(unpack_root.expanduser().resolve())
    except ValueError:
        # Archive itself need not live under unpack_root; member paths will be checked.
        pass
    size = resolved.stat().st_size
    if size > 8 * 1024 * 1024 * 1024:
        raise RestoreError("archive_bomb_risk", "archive exceeds 8GiB soft quota")
    if size < 16:
        raise RestoreError("archive_corrupt", "archive too small")


def prepare_restore_plan(
    *,
    source_snapshot_id: str,
    target_state_dir: Path | str,
    target_database_url: str,
    target_port: int | None = None,
    authorize_restore: bool = False,
    allow_nonempty_state: bool = False,
    allow_drop_existing: bool = False,
    empty_database_attested: bool = False,
) -> RestorePlan:
    if allow_drop_existing:
        raise RestoreError(
            "drop_forbidden",
            "refusing implicit clean/drop of existing business database",
        )
    target = Path(target_state_dir).expanduser().resolve()
    empty = verify_empty_restore_target(
        target_state_dir=target,
        database_url=target_database_url,
        allow_nonempty_state=allow_nonempty_state,
        empty_database_attested=empty_database_attested,
    )
    blockers = list(empty["blockers"])
    if not authorize_restore:
        blockers.append("restore_not_authorized")
    body = {
        "sourceSnapshotId": source_snapshot_id,
        "targetStateDir": str(target),
        "targetDbFp": _fingerprint_dsn(target_database_url),
        "targetPort": target_port,
        "authorizeRestore": authorize_restore,
        "emptyDatabaseAttested": empty_database_attested,
    }
    plan = RestorePlan(
        plan_id="rplan_" + uuid.uuid4().hex,
        plan_hash=_plan_hash(body),
        source_snapshot_id=source_snapshot_id,
        target_state_dir=str(target),
        target_database_url_fingerprint=_fingerprint_dsn(target_database_url),
        target_port=target_port,
        target_empty_verified=empty["ok"],
        gate_mode="blocked",
        status="blocked" if blockers else "prepared",
        blockers=blockers,
        authorize_restore=authorize_restore,
    )
    return plan


def restore_database_archive(
    *,
    plan: RestorePlan,
    archive_path: Path,
    unpack_root: Path,
    authorize_restore: bool = False,
    expected_plan_hash: str | None = None,
    execute_restore: bool = False,
    target_database_url: str | None = None,
    timeout_seconds: int = 3600,
) -> dict[str, Any]:
    """Import into an explicitly authorized, empty, isolated PostgreSQL target.

    Planning remains the default. A completed database import keeps the maintenance
    gate closed: objects, secrets and restored operations still need reconciliation.
    """
    if expected_plan_hash and expected_plan_hash != plan.plan_hash:
        raise RestoreError("stale_plan", "planHash mismatch")
    if not authorize_restore or not plan.authorize_restore:
        raise RestoreError("not_authorized", "restore_database_archive requires authorization")
    if plan.blockers:
        raise RestoreError("plan_blocked", ";".join(plan.blockers))
    if not plan.target_empty_verified or plan.status != "prepared":
        raise RestoreError("target_unverified", "A prepared empty-target plan is required")
    _reject_unsafe_archive_path(archive_path, unpack_root=unpack_root)
    if execute_restore:
        if expected_plan_hash != plan.plan_hash:
            raise RestoreError("stale_plan", "Execution requires the expected planHash")
        if not target_database_url:
            raise RestoreError("target_required", "Execution requires target_database_url")
        if _fingerprint_dsn(target_database_url) != plan.target_database_url_fingerprint:
            raise RestoreError("target_mismatch", "Target database differs from the restore plan")
        if _database_name(target_database_url) in _BUSINESS_DB_NAMES:
            raise RestoreError("business_database_refused", "Cannot restore into the business DB")
        if not 1 <= timeout_seconds <= 3600:
            raise RestoreError("invalid_timeout", "Restore timeout must be between 1 and 3600s")
    # Persist blocked gate before any destructive import would occur.
    settings = Settings(state_dir=Path(plan.target_state_dir))
    enter_maintenance_gate(
        settings,
        mode="restore",
        reason="restore_database_archive",
        restore_marker=True,
        requires_explicit_resume=True,
    )

    def outcome(status: str, detail: str, **extra: Any) -> dict[str, Any]:
        payload = {
            "planId": plan.plan_id,
            "archiveName": archive_path.name,
            "status": status,
            "detail": detail,
            **extra,
        }
        append_journal_event(settings, event_type="restore_database_" + status, payload=payload)
        return {
            "ok": status == "awaiting_reconciliation",
            "status": status,
            "detail": detail,
            "gateMode": "restore",
            "sourceUnchanged": True,
            **extra,
        }

    if not execute_restore:
        return outcome("blocked", "Archive validated; explicit execute_restore is required")
    pg_restore = shutil.which("pg_restore")
    if pg_restore is None:
        return outcome("blocked", "pg_restore binary unavailable")
    assert target_database_url is not None
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    from agentforge.operations.backup import verify_database_archive

    archive_check = verify_database_archive(archive_path)
    if not archive_check["ok"]:
        return outcome("blocked", "Archive is not a valid PostgreSQL custom-format dump")
    try:
        params = conninfo_to_dict(
            target_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        )
    except Exception:
        raise RestoreError("invalid_target", "Invalid PostgreSQL target URL") from None
    # Credentials never appear in argv, journal or returned diagnostic output.
    raw_password = params.pop("password", None)
    password = str(raw_password) if raw_password is not None else None
    params["connect_timeout"] = "10"
    conninfo = make_conninfo("", **params)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    if password is not None:
        env["PGPASSWORD"] = password
    try:
        _assert_database_empty(conninfo, password=password)
    except RestoreError as exc:
        return outcome("blocked", exc.message)
    append_journal_event(
        settings,
        event_type="restore_database_started",
        payload={"planId": plan.plan_id, "archiveSha256": archive_check["sha256"]},
    )
    cmd = [
        pg_restore,
        "--no-owner",
        "--no-acl",
        "--no-password",
        "--exit-on-error",
        "--single-transaction",
        "--format=custom",
        "--dbname",
        conninfo,
        str(archive_path.resolve()),
    ]
    try:
        # pg_restore stderr can contain connection details; spool and never expose it.
        with tempfile.TemporaryFile() as diagnostic:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=diagnostic,
                stderr=diagnostic,
                env=env,
                check=False,
                timeout=timeout_seconds,
            )
    except subprocess.TimeoutExpired:
        return outcome("failed", "pg_restore timed out; target remains gated")
    except OSError:
        return outcome("failed", "pg_restore could not be launched; target remains gated")
    if result.returncode != 0:
        return outcome(
            "failed", "pg_restore failed; target remains gated", exitCode=result.returncode
        )
    return outcome(
        "awaiting_reconciliation",
        "Database imported; verify restored epoch before resume",
        archiveSha256=archive_check["sha256"],
        exitCode=0,
    )


def _assert_database_empty(conninfo: str, *, password: str | None) -> None:
    import psycopg

    try:
        with psycopg.connect(conninfo, password=password, connect_timeout=10) as connection:
            # Inspect all user namespaces (including empty app/queue/graph schemas).
            row = connection.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' "
                "AND nspname NOT IN ('information_schema', 'public')) OR EXISTS ("
                "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public') OR EXISTS ("
                "SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='public') OR EXISTS ("
                "SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace "
                "WHERE n.nspname='public')"
            ).fetchone()
            if row is None or row[0]:
                raise RestoreError("target_not_empty", "Live target database is not empty")
    except RestoreError:
        raise
    except Exception:
        raise RestoreError(
            "target_probe_failed", "Could not verify live target emptiness"
        ) from None


def restore_owned_objects(
    *,
    plan: RestorePlan,
    objects_root: Path,
    dest_root: Path,
    authorize_restore: bool = False,
) -> dict[str, Any]:
    if not authorize_restore or not plan.authorize_restore:
        raise RestoreError("not_authorized", "restore_owned_objects requires authorization")
    if plan.blockers:
        raise RestoreError("plan_blocked", ";".join(plan.blockers))
    objects_root = objects_root.expanduser().resolve()
    dest_root = dest_root.expanduser().resolve()
    if not objects_root.is_dir():
        raise RestoreError("objects_missing", str(objects_root))
    # Refuse interactive user profile dumps (Roaming / Documents), not pytest Temp.
    parts_l = [p.lower() for p in dest_root.parts]
    joined = "\\".join(parts_l)
    if ".agentforge" not in parts_l and (
        "appdata\\roaming" in joined or parts_l[-1:] == ["documents"] or parts_l[-1:] == ["desktop"]
    ):
        raise RestoreError("refuse_private_profile", "will not restore into user profile dump")
    copied = 0
    rejected: list[str] = []
    dest_root.mkdir(parents=True, exist_ok=True)
    for dirpath, _dirnames, filenames in os.walk(objects_root):
        for name in filenames:
            src = Path(dirpath) / name
            if src.is_symlink():
                rejected.append(f"symlink:{name}")
                continue
            if ":" in name:
                rejected.append(f"ads:{name}")
                continue
            rel = src.relative_to(objects_root)
            dest = (dest_root / rel).resolve()
            try:
                dest.relative_to(dest_root)
            except ValueError:
                rejected.append(f"escape:{rel}")
                continue
            if src.stat().st_size > 512 * 1024 * 1024:
                rejected.append(f"too_large:{rel}")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(src.read_bytes())
            copied += 1
    if rejected:
        return {
            "ok": False,
            "status": "failed",
            "copied": copied,
            "rejected": rejected[:20],
            "gateMustStayBlocked": True,
            "sourceUnchanged": True,
        }
    return {"ok": True, "copied": copied, "rejected": [], "sourceUnchanged": True}
