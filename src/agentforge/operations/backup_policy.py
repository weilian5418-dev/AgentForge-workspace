"""Backup policy, schedule authorization, retention preview (D19-11)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agentforge.contracts.backup import (
    BackupPolicyView,
    BackupRetentionPreview,
    BackupRetentionPreviewItem,
    BackupSnapshotView,
)


class BackupPolicyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def plan_backup_policy(
    *,
    policy_version: str = "backup-policy-v1",
    daily_enabled: bool = False,
    pre_upgrade_required: bool = True,
    timezone: str = "UTC",
    retain_verified_days: int = 7,
    retain_minimum_verified: int = 1,
) -> BackupPolicyView:
    return BackupPolicyView(
        policy_id="bpol_" + uuid.uuid4().hex,
        policy_version=policy_version,
        daily_enabled=daily_enabled,
        pre_upgrade_required=pre_upgrade_required,
        max_concurrent=1,
        timezone=timezone,
        retain_verified_days=retain_verified_days,
        retain_minimum_verified=retain_minimum_verified,
        schedule_authorized=False,
        last_verified_snapshot_id=None,
        last_success_at=None,
        last_failure_reason=None,
    )


def schedule_authorized_backup(
    policy: BackupPolicyView,
    *,
    authorize_schedule: bool = False,
    enable_cron: bool = False,
) -> BackupPolicyView:
    """Enabling schedule is an explicit user action — never default-on at install."""
    if enable_cron and not authorize_schedule:
        raise BackupPolicyError(
            "schedule_not_authorized",
            "refusing to enable cron/scheduler without authorize_schedule",
        )
    if not authorize_schedule:
        raise BackupPolicyError(
            "schedule_not_authorized",
            "schedule_authorized remains false until explicit ops choice",
        )
    return policy.model_copy(
        update={
            "schedule_authorized": True,
            "daily_enabled": True if enable_cron else policy.daily_enabled,
        }
    )


def verify_backup_snapshot(snapshot: BackupSnapshotView) -> dict[str, Any]:
    if snapshot.partial:
        return {
            "ok": False,
            "status": "partial",
            "detail": "partial cannot become latest_good",
        }
    if snapshot.status != "verified" or not snapshot.verified:
        return {
            "ok": False,
            "status": snapshot.status,
            "detail": snapshot.detail or "snapshot not verified",
        }
    if snapshot.ciphertext_manifest_hash is None:
        return {"ok": False, "status": "unavailable", "detail": "missing ciphertext manifest"}
    return {"ok": True, "status": "verified", "snapshotId": snapshot.snapshot_id}


def preview_backup_retention(
    policy: BackupPolicyView,
    snapshots: list[BackupSnapshotView],
    *,
    now: datetime | None = None,
) -> BackupRetentionPreview:
    """Preview only — never physically deletes. Protects sole verified / parent deps."""
    now = now or _now()
    verified = [s for s in snapshots if s.verified and not s.partial]
    items: list[BackupRetentionPreviewItem] = []
    cutoff = now - timedelta(days=policy.retain_verified_days)

    # Map children depending on parents
    parents_needed = {s.parent_snapshot_id for s in snapshots if s.parent_snapshot_id}

    for snap in snapshots:
        reasons: list[str] = []
        action: str = "keep"
        if snap.snapshot_id == policy.last_verified_snapshot_id:
            reasons.append("last_verified")
            action = "keep"
        elif snap.snapshot_id in parents_needed:
            reasons.append("incremental_parent")
            action = "blocked"
        elif snap.verified and len(verified) <= policy.retain_minimum_verified:
            reasons.append("below_minimum_verified")
            action = "blocked"
        elif snap.verified and snap.cutoff_at:
            try:
                cut = datetime.fromisoformat(snap.cutoff_at.replace("Z", "+00:00"))
                if cut < cutoff and snap.snapshot_id != policy.last_verified_snapshot_id:
                    reasons.append("past_retain_window")
                    action = "candidate_delete"
                else:
                    reasons.append("within_retain_window")
            except ValueError:
                reasons.append("cutoff_unparseable")
                action = "blocked"
        elif not snap.verified:
            reasons.append("unverified_or_failed")
            action = "candidate_delete" if snap.status in {"failed", "partial"} else "blocked"
        else:
            reasons.append("default_keep")
        items.append(
            BackupRetentionPreviewItem(
                snapshot_id=snap.snapshot_id,
                action=action,  # type: ignore[arg-type]
                reasons=reasons,
            )
        )

    return BackupRetentionPreview(
        policy_id=policy.policy_id,
        items=items,
        physical_delete_allowed=False,
        note="preview only — does not delete snapshots",
    )


def persist_policy(path: Path, policy: BackupPolicyView) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(policy.model_dump(mode="json", by_alias=True), indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def load_policy(path: Path) -> BackupPolicyView | None:
    if not path.is_file():
        return None
    return BackupPolicyView.model_validate(json.loads(path.read_text(encoding="utf-8")))
