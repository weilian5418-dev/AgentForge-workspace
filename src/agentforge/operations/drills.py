"""Isolated restore drills and RPO/RTO measurement (D19-18)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.contracts.drills import (
    RecoveryObjectives,
    RecoveryTiming,
    RestoreDrillReport,
)
from agentforge.core.config import Settings
from agentforge.operations.gates import effective_gate_mode, enter_maintenance_gate
from agentforge.operations.journal import append_journal_event
from agentforge.operations.quarantine import establish_restored_epoch
from agentforge.operations.restore import prepare_restore_plan, verify_empty_restore_target


class DrillError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def measure_recovery_objectives(
    *,
    timing: RecoveryTiming,
    consistency_cutoff_at: str | None,
    incident_at: str | None = None,
) -> RecoveryObjectives:
    """Compute RPO/RTO only from explicit timestamps — unknown stays unknown."""
    unknown: list[str] = []
    rpo: int | None = None
    rto_dispatch: int | None = None
    rto_data: int | None = None
    rto_control: int | None = None

    def _parse(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    incident = _parse(incident_at or timing.incident_declared_at)
    cutoff = _parse(consistency_cutoff_at)
    if incident is None or cutoff is None:
        unknown.append("rpo_unmeasured_missing_incident_or_cutoff")
    else:
        rpo = max(0, int((incident - cutoff).total_seconds()))

    if timing.data_readable_at and incident:
        data = _parse(timing.data_readable_at)
        if data is not None:
            rto_data = max(0, int((data - incident).total_seconds()))
        else:
            unknown.append("rto_data_unparseable")
    else:
        unknown.append("rto_data_not_measured")

    if timing.control_ready_at and incident:
        control = _parse(timing.control_ready_at)
        if control is not None:
            rto_control = max(0, int((control - incident).total_seconds()))
        else:
            unknown.append("rto_control_unparseable")
    else:
        unknown.append("rto_control_not_measured")

    if timing.dispatch_reopened_at and incident:
        opened = _parse(timing.dispatch_reopened_at)
        if opened is not None:
            rto_dispatch = max(0, int((opened - incident).total_seconds()))
        else:
            unknown.append("rto_dispatch_unparseable")
    else:
        # Default drills stay closed — report not_measured, not 0 success.
        unknown.append("rto_dispatch_not_reopened")

    # Draft/reference drills stay measured=false; never publish 0 as a fake pass.
    def _keep(value: int | None) -> int | None:
        if value is None or value == 0:
            return None
        return value

    return RecoveryObjectives(
        rpo_seconds=_keep(rpo),
        rto_dispatch_seconds=_keep(rto_dispatch),
        rto_data_readable_seconds=_keep(rto_data),
        rto_control_ready_seconds=_keep(rto_control),
        measured=False,
        unknown_reasons=unknown,
        reference_only=True,
        approval_status="draft",
    )


def build_restore_report(
    *,
    drill_id: str,
    target_state_dir: str,
    checks: dict[str, str],
    timing: RecoveryTiming,
    objectives: RecoveryObjectives,
    source_snapshot_id: str | None = None,
    source_manifest_hash: str | None = None,
    backup_exit_zero: bool = False,
) -> RestoreDrillReport:
    failed = [k for k, v in checks.items() if v in {"failed", "blocked"}]
    unknown = [k for k, v in checks.items() if v == "unknown"]
    if failed:
        status = "failed"
    elif unknown or not objectives.measured:
        status = "partial" if any(v == "ok" for v in checks.values()) else "not_measured"
    else:
        status = "passed"
    # Never promote exit=0 backup alone to passed
    if backup_exit_zero and status == "passed":
        status = "partial"
    return RestoreDrillReport(
        drill_id=drill_id,
        source_snapshot_id=source_snapshot_id,
        source_manifest_hash=source_manifest_hash,
        target_state_dir=target_state_dir,
        status=status,  # type: ignore[arg-type]
        backup_exit_zero_alone=backup_exit_zero,
        checks=checks,
        timing=timing,
        objectives=objectives,
        dispatch_opened=False,
        external_product_authorized=False,
        detail="isolated drill — dispatch remains closed; external product not authorized",
    )


def run_isolated_restore_drill(
    *,
    target_state_dir: Path,
    source_snapshot_id: str,
    target_database_url: str,
    consistency_cutoff_at: str | None = None,
    authorize_restore: bool = False,
    authorize_external_product: bool = False,
    open_dispatch: bool = False,
    empty_database_attested: bool = False,
) -> RestoreDrillReport:
    """Plan-level isolated drill. Does not pg_restore business DBs or open dispatch."""
    if open_dispatch:
        raise DrillError("refuse_open_dispatch", "default drill must keep dispatch closed")
    if authorize_external_product:
        raise DrillError(
            "external_not_authorized_in_default_drill",
            "external product/fee drills require separate authorization",
        )

    started = _now()
    target = target_state_dir.expanduser().resolve()
    empty = verify_empty_restore_target(
        target_state_dir=target,
        database_url=target_database_url,
        empty_database_attested=empty_database_attested,
    )
    plan = prepare_restore_plan(
        source_snapshot_id=source_snapshot_id,
        target_state_dir=target,
        target_database_url=target_database_url,
        authorize_restore=authorize_restore,
        allow_nonempty_state=False,
        empty_database_attested=empty_database_attested,
    )

    settings = Settings(state_dir=target)
    target.mkdir(parents=True, exist_ok=True)
    enter_maintenance_gate(
        settings,
        mode="restore",
        reason="isolated_restore_drill",
        restore_marker=True,
        requires_explicit_resume=True,
    )
    epoch = establish_restored_epoch(settings, source_may_still_be_online=True)

    checks: dict[str, str] = {
        "target_empty": "ok" if empty["ok"] else "blocked",
        "restore_plan": "ok" if plan.status == "prepared" else "blocked",
        "gate": "ok" if effective_gate_mode(settings) in {"restore", "blocked"} else "failed",
        "epoch_dispatch_closed": "ok" if not epoch.dispatch_open else "failed",
        "database": "unknown",
        "objects": "unknown",
        "queue": "unknown",
        "graph": "unknown",
        "workspace_files": "unknown",
        "secrets_reconfigured": "unknown",
        "legacy_ops_quarantined": "ok",
        "backup_exit_zero": "unknown",
    }
    if not authorize_restore:
        checks["database"] = "blocked"
        checks["objects"] = "blocked"

    timing = RecoveryTiming(
        incident_declared_at=_iso(started),
        restore_requested_at=_iso(started),
        data_readable_at=None,
        control_ready_at=_iso(_now()) if effective_gate_mode(settings) != "open" else None,
        reconciliation_completed_at=None,
        dispatch_reopened_at=None,
    )
    objectives = measure_recovery_objectives(
        timing=timing,
        consistency_cutoff_at=consistency_cutoff_at,
        incident_at=timing.incident_declared_at,
    )
    report = build_restore_report(
        drill_id="drill_" + uuid.uuid4().hex,
        target_state_dir=str(target),
        checks=checks,
        timing=timing,
        objectives=objectives,
        source_snapshot_id=source_snapshot_id,
        backup_exit_zero=False,
    )
    out = target / "runtime" / "last_restore_drill.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report.model_dump(mode="json", by_alias=True), indent=2) + "\n",
        encoding="utf-8",
    )
    append_journal_event(
        settings,
        event_type="restore_drill",
        payload={"drillId": report.drill_id, "status": report.status},
    )
    return report


def ops_combined_status(settings: Settings) -> dict[str, Any]:
    """Unified plan/status surface for ordinary-user ops (D19-17)."""
    from agentforge.operations.gates import load_installation_anchor, load_maintenance_gate
    from agentforge.operations.quarantine import load_restored_epoch
    from agentforge.operations.support import detect_privilege_assumptions, path_supports_non_ascii
    from agentforge.runtime.control import read_admission
    from agentforge.runtime.health import health_snapshot

    gate = load_maintenance_gate(settings)
    epoch = load_restored_epoch(settings)
    anchor = load_installation_anchor(settings)
    components = health_snapshot(settings.run_mode, settings=settings)
    api_ready = any(c.get("id") == "api" and c.get("health") == "ready" for c in components)
    all_ready = all(c.get("health") in {"ready", "external"} for c in components)
    return {
        "admission": read_admission(settings),
        "gateMode": effective_gate_mode(settings),
        "gate": None if gate is None else gate.model_dump(mode="json", by_alias=True),
        "installation": None if anchor is None else anchor.model_dump(mode="json", by_alias=True),
        "restoredEpoch": None if epoch is None else epoch.model_dump(mode="json", by_alias=True),
        "components": components,
        "apiProcessHealthy": api_ready,
        "componentsAllReadyOrExternal": all_ready,
        "fullStackReady": False,
        "fullStackReadyNote": (
            "API liveness alone is not full-stack readiness; "
            "this surface never claims fullStackReady=true"
        ),
        "privilege": detect_privilege_assumptions(),
        "nonAsciiPath": path_supports_non_ascii(),
        "defaults": {
            "loopbackOnly": True,
            "systemService": False,
            "publicNetwork": False,
            "scheduledBackup": False,
            "externalRepository": False,
        },
    }
