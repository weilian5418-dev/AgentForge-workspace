"""Backup trust roots and key resolution (D19-10)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


class TrustError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_backup_key(key_ref: str) -> bytes:
    """Resolve key material from env or local trust store — never log the bytes."""
    if not key_ref or key_ref.startswith("http"):
        raise TrustError("invalid_key_ref", "key_ref must be a local trust reference")
    env_name = f"AGENTFORGE_BACKUP_KEY_{key_ref.upper().replace('-', '_')}"
    if env_name in os.environ:
        raw = os.environ[env_name].encode("utf-8")
        if len(raw) < 16:
            raise TrustError("weak_key", "backup key too short")
        return hashlib.sha256(raw).digest()
    # Local trust file under state (path provided as key_ref=file:...)
    if key_ref.startswith("file:"):
        path = Path(key_ref.removeprefix("file:")).expanduser()
        if not path.is_file():
            raise TrustError("key_file_missing", str(path))
        data = path.read_bytes()
        if len(data) < 16:
            raise TrustError("weak_key", "backup key file too short")
        return hashlib.sha256(data).digest()
    raise TrustError(
        "key_unavailable",
        f"no secure backend for key_ref={key_ref}; set {env_name} or file: path",
    )


def authenticate_backup_source(
    *,
    manifest_hash: str,
    signature: str | None,
    trust_root_ref: str | None,
) -> dict[str, Any]:
    if not trust_root_ref:
        return {
            "ok": False,
            "status": "unavailable",
            "detail": "trust root not configured",
        }
    if not signature:
        return {
            "ok": False,
            "status": "rejected",
            "detail": "missing signature",
        }
    # Expect signature = sha256(trust_root_ref + ":" + manifest_hash) hex for local trust.
    expected = hashlib.sha256(f"{trust_root_ref}:{manifest_hash}".encode()).hexdigest()
    if not hmac_compare(signature, expected):
        return {
            "ok": False,
            "status": "rejected",
            "detail": "signature mismatch or unknown trust root",
        }
    return {"ok": True, "status": "authenticated", "trustRootRef": trust_root_ref}


def hmac_compare(a: str, b: str) -> bool:
    if len(a) != len(b):
        return False
    result = 0
    for x, y in zip(a.encode(), b.encode(), strict=True):
        result |= x ^ y
    return result == 0


def commit_verified_snapshot(
    *,
    snapshot_dir: Path,
    snapshot_id: str,
    manifest_hash: str,
    partial: bool,
) -> dict[str, Any]:
    if partial:
        raise TrustError(
            "partial_not_latest_good",
            "partial snapshots must not be promoted to latest_good",
        )
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    latest = snapshot_dir / "latest_good.json"
    payload = {
        "snapshotId": snapshot_id,
        "manifestHash": manifest_hash,
        "partial": False,
        "verified": True,
    }
    tmp = latest.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(latest)
    return payload
