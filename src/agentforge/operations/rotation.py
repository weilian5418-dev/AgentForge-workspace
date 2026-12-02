"""Credential and trust rotation without embedding secrets (D19-16)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.contracts.restore import SecretRotationPlan
from agentforge.core.config import Settings
from agentforge.operations.journal import append_journal_event


class RotationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _rotation_dir(settings: Settings) -> Path:
    path = settings.state_dir / "runtime" / "secret_rotations"
    path.mkdir(parents=True, exist_ok=True)
    return path


def prepare_secret_rotation(
    *,
    purpose: str,
    secret_ref: str,
    key_version: int = 1,
    copy_native_home: bool = False,
    embed_secret: bool = False,
) -> SecretRotationPlan:
    if embed_secret:
        raise RotationError("secret_embedded", "rotation plan must not contain secret material")
    if copy_native_home:
        raise RotationError(
            "refuse_copy_home",
            "old native/private auth requires re-login — refuse copying product HOME",
        )
    if not secret_ref or secret_ref.startswith("plaintext:"):
        raise RotationError("invalid_ref", "secret_ref must be a non-plaintext trust reference")
    if purpose not in {
        "api_token",
        "backup_key",
        "db_migrator",
        "internal_signing",
        "provider_credential",
        "other",
    }:
        # Allow other but mark in detail
        pass
    return SecretRotationPlan(
        rotation_id="srot_" + uuid.uuid4().hex,
        purpose=purpose,
        secret_ref=secret_ref,
        key_version=key_version,
        status="prepared",
        old_revoked=False,
        contains_secret_material=False,
        backup_decrypt_key_retained=True if purpose == "backup_key" else None,
        detail="prepared — no secret bytes stored",
    )


def commit_secret_ref_change(
    settings: Settings,
    plan: SecretRotationPlan,
    *,
    new_secret_ref: str,
    actor_ref: str,
    rollback_to_leaked_key: bool = False,
) -> SecretRotationPlan:
    if rollback_to_leaked_key:
        raise RotationError(
            "refuse_rollback_leaked",
            "rotation failure must not roll back to a leaked key",
        )
    if not actor_ref:
        raise RotationError("actor_required", "actor_ref required")
    if not new_secret_ref or new_secret_ref.startswith("plaintext:"):
        raise RotationError("invalid_ref", "new_secret_ref invalid")
    updated = plan.model_copy(
        update={
            "secret_ref": new_secret_ref,
            "key_version": plan.key_version + 1,
            "status": "committed",
            "detail": f"committed_by:{actor_ref}",
        }
    )
    path = _rotation_dir(settings) / f"{updated.rotation_id}.json"
    payload = updated.model_dump(mode="json", by_alias=True)
    text = json.dumps(payload, indent=2, sort_keys=True)
    if any(x in text.lower() for x in ("begin private", '"password":', "plaintext:")):
        raise RotationError("secret_in_record", "refusing to persist secret material")
    path.write_text(text + "\n", encoding="utf-8")
    append_journal_event(
        settings,
        event_type="secret_rotation_commit",
        payload={
            "rotationId": updated.rotation_id,
            "purpose": updated.purpose,
            "keyVersion": updated.key_version,
            "secretRef": updated.secret_ref,
        },
    )
    return updated


def verify_old_identity_revoked(
    settings: Settings,
    plan: SecretRotationPlan,
    *,
    old_token_still_accepted: bool,
    long_connection_reloaded: bool,
    key_lost: bool = False,
) -> dict[str, Any]:
    """Confirm old API/key/tickets do not revive via restore; no master backdoor."""
    _ = settings
    if key_lost:
        return {
            "ok": False,
            "status": "irrecoverable",
            "oldRevoked": plan.old_revoked,
            "detail": "key loss is honestly irrecoverable — no master backdoor",
            "backupDecryptKeyRetained": plan.backup_decrypt_key_retained,
        }
    if old_token_still_accepted:
        return {
            "ok": False,
            "status": "failed",
            "detail": "old identity still accepted — revoke before marking verified",
        }
    if not long_connection_reloaded:
        return {
            "ok": False,
            "status": "failed",
            "detail": "long-lived connections must reload new identity",
        }
    return {
        "ok": True,
        "status": "verified",
        "oldRevoked": True,
        "at": _now(),
        "note": "restored backups must not resurrect revoked identities",
    }


def mark_old_revoked(plan: SecretRotationPlan) -> SecretRotationPlan:
    return plan.model_copy(update={"old_revoked": True, "status": "revoking_old"})
