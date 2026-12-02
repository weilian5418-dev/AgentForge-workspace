"""Upgrade planning and failed-upgrade recovery (D19-15)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from agentforge.contracts.operations import CompatibilityVector
from agentforge.contracts.restore import UpgradePlan
from agentforge.core.config import Settings
from agentforge.operations.compatibility import capture_version_vector, evaluate_compatibility
from agentforge.operations.gates import enter_maintenance_gate
from agentforge.operations.journal import append_journal_event


class UpgradeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _hash(body: dict[str, Any]) -> str:
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


DEFAULT_UPGRADE_STEPS: tuple[str, ...] = (
    "acquire_maintenance_lock",
    "enter_gate_drain",
    "full_drain_and_freeze_writers",
    "verified_pre_upgrade_backup",
    "side_by_side_release_prepare",
    "run_versioned_migrations_short_lived_role",
    "apply_minimal_grants",
    "config_candidate_atomic_switch",
    "start_control_dispatch_disabled",
    "verify_migration_vector",
    "explicit_user_resume",
)


def plan_upgrade(
    *,
    to_package_version: str,
    to_alembic_revision: str,
    from_vector: CompatibilityVector | None = None,
    verified_backup_available: bool = False,
    side_by_side_release_ready: bool = False,
) -> UpgradePlan:
    actual = from_vector or capture_version_vector(package_version="0.1.0")
    target = CompatibilityVector(
        package_version=to_package_version,
        python_version=actual.python_version,
        platform=actual.platform,
        app_alembic_revision=to_alembic_revision,
        queue_schema_version=actual.queue_schema_version,
        graph_checkpointer_version=actual.graph_checkpointer_version,
        serde_version=actual.serde_version,
        deployment_epoch=actual.deployment_epoch,
    )
    blockers: list[str] = []
    if not verified_backup_available:
        blockers.append("verified_pre_upgrade_backup_required")
    if not side_by_side_release_ready:
        blockers.append("side_by_side_release_required")
    body = {
        "from": actual.model_dump(mode="json", by_alias=True),
        "to": target.model_dump(mode="json", by_alias=True),
        "steps": list(DEFAULT_UPGRADE_STEPS),
    }
    return UpgradePlan(
        plan_id="uplan_" + uuid.uuid4().hex,
        plan_hash=_hash(body),
        from_vector=actual,
        to_vector=target,
        steps=list(DEFAULT_UPGRADE_STEPS),
        requires_verified_backup=True,
        side_by_side_release=True,
        allow_downgrade=False,
        allow_stamp_head=False,
        allow_inplace_pip=False,
        status="pending",
        blockers=blockers,
    )


def verify_migration_vector(
    *,
    required: CompatibilityVector,
    actual: CompatibilityVector | None = None,
    queue_ok: bool | None = None,
    graph_ok: bool | None = None,
) -> dict[str, Any]:
    actual = actual or capture_version_vector(package_version=required.package_version)
    report = evaluate_compatibility(required=required, actual=actual)
    reasons = list(report.reasons)
    if queue_ok is False:
        reasons.append("queue_schema_mismatch_or_unverified")
    if graph_ok is False:
        reasons.append("graph_checkpointer_mismatch_or_unverified")
    if queue_ok is None:
        reasons.append("queue_schema:unmeasured")
    if graph_ok is None:
        reasons.append("graph_checkpointer:unmeasured")
    ok = report.decision == "compatible" and queue_ok is True and graph_ok is True
    return {
        "ok": ok,
        "decision": "compatible" if ok else "blocked",
        "reasons": reasons,
        "appRevision": actual.app_alembic_revision,
        "note": "app/queue/graph versions checked separately; stamp head forbidden",
    }


def apply_upgrade_steps(
    settings: Settings,
    plan: UpgradePlan,
    *,
    expected_plan_hash: str,
    authorize_migrate: bool = False,
    inplace_pip: bool = False,
    stamp_head: bool = False,
) -> dict[str, Any]:
    if expected_plan_hash != plan.plan_hash:
        raise UpgradeError("stale_plan", "planHash mismatch")
    if inplace_pip or stamp_head:
        raise UpgradeError(
            "unsafe_upgrade",
            "refusing inplace pip upgrade or alembic stamp head",
        )
    if not authorize_migrate:
        raise UpgradeError("not_authorized", "authorize_migrate required")
    if plan.blockers:
        raise UpgradeError("plan_blocked", ";".join(plan.blockers))

    enter_maintenance_gate(
        settings,
        mode="maintenance",
        reason="apply_upgrade_steps",
        requires_explicit_resume=True,
    )
    receipts: list[dict[str, Any]] = []
    for step in plan.steps:
        if step == "run_versioned_migrations_short_lived_role":
            receipts.append(
                {
                    "step": step,
                    "status": "skipped",
                    "detail": "DDL requires short-lived migrator role — not executed by resident worker",
                }
            )
            continue
        if step == "explicit_user_resume":
            receipts.append({"step": step, "status": "awaiting_resume"})
            continue
        receipts.append({"step": step, "status": "recorded", "at": _now()})
        append_journal_event(
            settings,
            event_type="upgrade_step",
            payload={"step": step, "planId": plan.plan_id},
        )
    return {
        "ok": False,
        "status": "awaiting_resume",
        "receipts": receipts,
        "gateMode": "maintenance",
        "note": "dispatch stays blocked until explicit resume after verification",
    }


def plan_failed_upgrade_recovery(
    *,
    plan: UpgradePlan,
    failed_step: str,
    tested_downgrade_compatible: bool = False,
    verified_backup_restorable: bool = False,
) -> dict[str, Any]:
    """Rollback only via tested compatibility or full backup restore — never default downgrade."""
    options: list[str] = []
    blockers: list[str] = []
    if tested_downgrade_compatible:
        options.append("tested_package_compatible_rollback")
    else:
        blockers.append("default_downgrade_forbidden")
    if verified_backup_restorable:
        options.append("restore_verified_backup_to_isolated_target")
    else:
        blockers.append("no_verified_backup_restore_path")
    return {
        "planId": plan.plan_id,
        "failedStep": failed_step,
        "gateMustStayBlocked": True,
        "options": options,
        "blockers": blockers,
        "refuse": ["alembic_stamp_head", "inplace_pip_downgrade", "silent_continue"],
        "at": _now(),
    }
