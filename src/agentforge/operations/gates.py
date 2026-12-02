"""Persistent installation-level maintenance / restore gate (D19-04)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agentforge.contracts.operations import GateMode, InstallationAnchor, MaintenanceGateView
from agentforge.core.config import Settings

GateDecision = Literal["allow", "deny"]


class GateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _gate_path(state_dir: Path) -> Path:
    return Path(state_dir) / "runtime" / "maintenance_gate.json"


def _anchor_path(state_dir: Path) -> Path:
    return Path(state_dir) / "runtime" / "installation_anchor.json"


def _restore_marker_path(state_dir: Path) -> Path:
    return Path(state_dir) / "runtime" / "restore_marker.json"


def write_installation_anchor(state_dir: Path, anchor: InstallationAnchor) -> None:
    path = _anchor_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(anchor.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def load_installation_anchor(state_dir: Path | Settings) -> InstallationAnchor | None:
    root = state_dir.state_dir if isinstance(state_dir, Settings) else Path(state_dir)
    path = _anchor_path(root)
    if not path.is_file():
        return None
    try:
        return InstallationAnchor.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def enter_maintenance_gate(
    state_dir: Path | Settings,
    *,
    mode: GateMode,
    reason: str | None = None,
    installation_id: str | None = None,
    deployment_id: str | None = None,
    deployment_epoch: int = 1,
    maintenance_operation_id: str | None = None,
    requires_explicit_resume: bool = True,
    restore_marker: bool = False,
) -> MaintenanceGateView:
    root = state_dir.state_dir if isinstance(state_dir, Settings) else Path(state_dir)
    root.joinpath("runtime").mkdir(parents=True, exist_ok=True)
    anchor = load_installation_anchor(root)
    view = MaintenanceGateView(
        installation_id=installation_id or (anchor.installation_id if anchor else "inst_unknown"),
        deployment_id=deployment_id or (anchor.deployment_id if anchor else "dep_unknown"),
        deployment_epoch=deployment_epoch
        if anchor is None
        else max(deployment_epoch, anchor.deployment_epoch),
        mode=mode,
        reason=reason,
        maintenance_operation_id=maintenance_operation_id,
        requires_explicit_resume=requires_explicit_resume,
        restore_marker=restore_marker or _restore_marker_path(root).exists(),
        updated_at=_now(),
    )
    path = _gate_path(root)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(view.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    if restore_marker or mode == "restore":
        marker = _restore_marker_path(root)
        marker.write_text(
            json.dumps({"setAt": _now(), "reason": reason}, indent=2) + "\n",
            encoding="utf-8",
        )
    try:
        from agentforge.operations.journal import append_journal_event

        append_journal_event(
            root,
            event_type="maintenance_gate",
            payload={
                "mode": mode,
                "reason": reason,
                "installationId": view.installation_id,
                "deploymentId": view.deployment_id,
                "requiresExplicitResume": requires_explicit_resume,
                "restoreMarker": view.restore_marker,
            },
        )
    except OSError:
        pass
    return view


def load_maintenance_gate(state_dir: Path | Settings) -> MaintenanceGateView | None:
    root = state_dir.state_dir if isinstance(state_dir, Settings) else Path(state_dir)
    path = _gate_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return MaintenanceGateView.model_validate(data)
    except (OSError, json.JSONDecodeError, ValueError):
        # Corrupt gate → fail closed
        return MaintenanceGateView(
            installation_id="inst_corrupt",
            deployment_id="dep_corrupt",
            deployment_epoch=1,
            mode="blocked",
            reason="gate_file_corrupt",
            requires_explicit_resume=True,
            restore_marker=_restore_marker_path(root).exists(),
            updated_at=_now(),
        )


def effective_gate_mode(settings: Settings) -> GateMode:
    """Resolve gate with restore-marker fail-closed semantics."""
    root = settings.state_dir
    if _restore_marker_path(root).exists():
        gate = load_maintenance_gate(root)
        if gate is None or gate.mode == "open":
            return "blocked"
        return gate.mode
    gate = load_maintenance_gate(root)
    if gate is None:
        # No gate file: only "open" for brand-new installs without restore marker.
        # Missing control after restore is handled above; missing gate on fresh tree
        # stays undecided → callers must not treat as open when restore history exists.
        return "open"
    return gate.mode


def assert_dispatch_allowed(
    settings: Settings,
    *,
    intent: str = "new_work",
) -> dict[str, Any]:
    """Final send / new-work gate. stop/cancel/status remain allowed when blocked."""
    if intent in {"stop_cancel", "status", "receipt", "audit"}:
        return {
            "decision": "allow",
            "intent": intent,
            "gateMode": effective_gate_mode(settings),
            "detail": "control_path_priority",
        }
    mode = effective_gate_mode(settings)
    if mode in {"blocked", "maintenance", "restore", "drain"}:
        raise GateError(
            "dispatch_denied",
            f"maintenance gate mode={mode} refuses intent={intent}",
        )
    # Restored epoch / legacy quarantine (D19-13)
    try:
        from agentforge.operations.quarantine import (
            QuarantineError,
            assert_no_legacy_dispatch,
        )

        assert_no_legacy_dispatch(settings, intent=intent)
    except QuarantineError as exc:
        raise GateError(exc.code, exc.message) from exc
    # Also respect classic admission mirror when gate is open
    from agentforge.runtime.control import read_admission_ignoring_gate

    admission = read_admission_ignoring_gate(settings)
    if admission != "open":
        raise GateError(
            "dispatch_denied",
            f"platform admission={admission} refuses intent={intent}",
        )
    return {"decision": "allow", "intent": intent, "gateMode": mode, "admission": admission}


def resume_after_verified_maintenance(
    settings: Settings,
    *,
    actor_ref: str,
    acknowledge_risks: bool = False,
    verified: bool = False,
) -> MaintenanceGateView:
    if not acknowledge_risks or not verified:
        raise GateError(
            "resume_refused",
            "explicit acknowledgeRisks and verified=true required",
        )
    if _restore_marker_path(settings.state_dir).exists():
        raise GateError(
            "restore_marker_present",
            "clear restore reconciliation before resume",
        )
    gate = load_maintenance_gate(settings.state_dir)
    if gate is None:
        raise GateError("gate_missing", "no maintenance gate to resume")
    if not gate.requires_explicit_resume and gate.mode == "open":
        return gate
    return enter_maintenance_gate(
        settings,
        mode="open",
        reason=f"resumed_by:{actor_ref}",
        installation_id=gate.installation_id,
        deployment_id=gate.deployment_id,
        deployment_epoch=gate.deployment_epoch,
        requires_explicit_resume=False,
        restore_marker=False,
    )


def start_may_open_admission(settings: Settings) -> tuple[bool, str]:
    """Whether `agentforge start` may write admission=open."""
    if _restore_marker_path(settings.state_dir).exists():
        return False, "restore_marker_present"
    gate = load_maintenance_gate(settings.state_dir)
    if gate is not None and gate.mode in {"blocked", "maintenance", "restore", "drain"}:
        if gate.requires_explicit_resume:
            return False, f"gate_requires_resume:mode={gate.mode}"
        if gate.mode != "open":
            return False, f"gate_mode={gate.mode}"
    return True, "ok"
