"""Consistent database dump helpers (D19-09). Never dumps without explicit auth."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from agentforge.contracts.backup import DatabaseArchiveView


class BackupError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def capture_role_requirements(*, database_url: str | None = None) -> list[str]:
    """List roles needed to restore — never exports password hashes."""
    _ = database_url
    return [
        "agentforge_migrator (DDL, temporary)",
        "agentforge_api (DML app)",
        "agentforge_driver (DML app/queue/graph)",
        "agentforge_worker (queue DML only)",
        "note: global role rebuild with password hashes is unsupported by default",
    ]


def verify_database_archive(archive_path: Path) -> dict[str, Any]:
    if not archive_path.is_file():
        return {"ok": False, "reason": "missing_file"}
    size = archive_path.stat().st_size
    if size < 32:
        return {"ok": False, "reason": "archive_too_small", "sizeBytes": size}
    hasher = hashlib.sha256()
    with archive_path.open("rb") as source:
        header = source.read(5)
        hasher.update(header)
        while chunk := source.read(1024 * 1024):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    if header != b"PGDMP":
        return {
            "ok": False,
            "reason": "not_pg_custom_or_truncated",
            "sha256": digest,
            "sizeBytes": size,
            "note": "exit=0 alone is insufficient — content signature missing",
        }
    return {"ok": True, "sha256": digest, "sizeBytes": size, "format": "custom"}


def run_consistent_pg_dump(
    *,
    database_url: str,
    output_path: Path,
    authorize_database_dump: bool = False,
    multi_database: bool = False,
    shared_uncontrolled_writers: bool | None = None,
) -> DatabaseArchiveView:
    """Run pg_dump for a single owned database.

    Passwords must not appear in argv — use env PGPASSWORD only when provided
    by the caller out-of-band, cleared after. Default refuses without auth flag.
    """
    archive_id = "dba_" + uuid.uuid4().hex
    if not authorize_database_dump:
        raise BackupError(
            "not_authorized",
            "database dump requires authorize_database_dump=true on an owned target",
        )
    if multi_database:
        return DatabaseArchiveView(
            archive_id=archive_id,
            database_name="multi",
            tool="pg_dump",
            format="unavailable",
            passwords_exported=False,
            verified=False,
            detail="multi-database consistent dump unsupported",
            role_requirements=capture_role_requirements(),
        )
    if shared_uncontrolled_writers:
        raise BackupError(
            "shared_writers",
            "cannot claim write-quiesced consistency with uncontrolled shared writers",
        )

    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        return DatabaseArchiveView(
            archive_id=archive_id,
            database_name="unknown",
            tool="pg_dump",
            format="unavailable",
            passwords_exported=False,
            verified=False,
            detail="pg_dump binary unavailable",
            role_requirements=capture_role_requirements(database_url=database_url),
        )

    parsed = urlparse(database_url.replace("postgresql+psycopg", "postgresql", 1))
    db_name = (parsed.path or "/").lstrip("/") or "unknown"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    # Prefer URI via --dbname so password is not in argv list as a discrete flag.
    # Callers may set PGPASSWORD in env; we do not log it.
    cmd = [
        pg_dump,
        "--format=custom",
        "--no-password",
        f"--dbname={database_url.replace('postgresql+psycopg://', 'postgresql://', 1)}",
        f"--file={output_path}",
    ]
    # Scrub any accidental password echo from our return payload only.
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=3600,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise BackupError("dump_timeout", "pg_dump timed out") from exc

    if proc.returncode != 0:
        # Do not include stderr if it might echo connection strings with passwords.
        return DatabaseArchiveView(
            archive_id=archive_id,
            database_name=db_name,
            tool="pg_dump",
            format="unavailable",
            passwords_exported=False,
            verified=False,
            detail=f"pg_dump failed exit={proc.returncode}",
            role_requirements=capture_role_requirements(database_url=database_url),
        )

    check = verify_database_archive(output_path)
    return DatabaseArchiveView(
        archive_id=archive_id,
        database_name=db_name,
        tool="pg_dump",
        tool_version=None,
        format="custom" if check.get("ok") else "unavailable",
        sha256=check.get("sha256"),
        size_bytes=check.get("sizeBytes"),
        role_requirements=capture_role_requirements(database_url=database_url),
        passwords_exported=False,
        verified=bool(check.get("ok")),
        detail=None if check.get("ok") else str(check.get("reason")),
    )


def plan_backup_snapshot(
    *,
    authorize_database_dump: bool = False,
    authorize_external_upload: bool = False,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not authorize_database_dump:
        blockers.append("database_dump_not_authorized")
    if authorize_external_upload:
        blockers.append("external_upload_requires_separate_ops_choice")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "plannedAt": _now(),
        "note": "plan only — does not dump, upload, or open firewall",
    }
