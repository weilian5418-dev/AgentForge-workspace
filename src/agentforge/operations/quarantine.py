"""Restored epoch and legacy dispatch quarantine (D19-13)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agentforge.contracts.operations import InstallationAnchor
from agentforge.contracts.restore import QuarantineItem, RestoredEpochView
from agentforge.core.config import Settings
from agentforge.operations.gates import (
    enter_maintenance_gate,
    load_installation_anchor,
    write_installation_anchor,
)


class QuarantineError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


Disposition = Literal[
    "quarantined",
    "unknown",
    "observe_only",
    "requires_new_operation",
    "blocked",
]


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _epoch_path(state_dir: Path) -> Path:
    return Path(state_dir) / "runtime" / "restored_epoch.json"


def _quarantine_path(state_dir: Path) -> Path:
    return Path(state_dir) / "runtime" / "dispatch_quarantine.jsonl"


def establish_restored_epoch(
    settings: Settings,
    *,
    source_may_still_be_online: bool = True,
    bump_epoch: bool = True,
) -> RestoredEpochView:
    """Create a new deployment/restore epoch; never auto-open dispatch."""
    root = settings.state_dir
    root.joinpath("runtime").mkdir(parents=True, exist_ok=True)
    anchor = load_installation_anchor(root)
    if anchor is None:
        anchor = InstallationAnchor(
            installation_id="inst_" + uuid.uuid4().hex,
            deployment_id="dep_" + uuid.uuid4().hex,
            deployment_epoch=1,
            created_at=_now(),
            state_root=str(root.resolve()),
            initialized=True,
        )
    new_epoch = anchor.deployment_epoch + (1 if bump_epoch else 0)
    new_deployment_id = "dep_" + uuid.uuid4().hex
    updated = InstallationAnchor(
        installation_id=anchor.installation_id,
        deployment_id=new_deployment_id,
        deployment_epoch=new_epoch,
        created_at=anchor.created_at,
        state_root=str(root.resolve()),
        release_id=anchor.release_id,
        initialized=True,
    )
    write_installation_anchor(root, updated)
    view = RestoredEpochView(
        installation_id=updated.installation_id,
        deployment_id=updated.deployment_id,
        deployment_epoch=updated.deployment_epoch,
        restore_epoch=new_epoch,
        source_may_still_be_online=source_may_still_be_online,
        dispatch_open=False,
        legacy_tokens_valid=False,
    )
    path = _epoch_path(root)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(view.model_dump(mode="json", by_alias=True), indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    enter_maintenance_gate(
        settings,
        mode="restore",
        reason="establish_restored_epoch",
        installation_id=updated.installation_id,
        deployment_id=updated.deployment_id,
        deployment_epoch=updated.deployment_epoch,
        requires_explicit_resume=True,
        restore_marker=True,
    )
    if source_may_still_be_online:
        # Explicit: target must not open while source might still write.
        pass
    return view


def load_restored_epoch(settings: Settings) -> RestoredEpochView | None:
    path = _epoch_path(settings.state_dir)
    if not path.is_file():
        return None
    try:
        return RestoredEpochView.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def classify_restored_operation(
    *,
    source_kind: str,
    source_id: str,
    send_deterministic: bool | None = None,
    source_stopped_evidence: str | None = None,
    has_once_authorization: bool = False,
    has_open_lease: bool = False,
    json_rpc_session_id: str | None = None,
) -> QuarantineItem:
    """JSON-RPC/sessionId/DB row alone are not idempotency proofs."""
    _ = json_rpc_session_id
    disposition: Disposition = "quarantined"
    detail = None
    if has_open_lease or has_once_authorization:
        disposition = "blocked"
        detail = "legacy lease/once authorization is not auto-valid after restore"
    elif send_deterministic is None or source_stopped_evidence is None:
        disposition = "unknown"
        detail = "queued ops after snapshot cutoff without stop evidence → unknown"
    elif send_deterministic is False:
        disposition = "requires_new_operation"
        detail = "non-deterministic send cannot be safely replayed"
    else:
        disposition = "observe_only"
        detail = "deterministic send still requires observe-only until reconciled"
    return QuarantineItem(
        item_id="qitem_" + uuid.uuid4().hex,
        source_kind=source_kind,
        source_id=source_id,
        disposition=disposition,
        send_deterministic=send_deterministic,
        source_stopped_evidence=source_stopped_evidence,
        detail=detail,
    )


def quarantine_legacy_dispatch(
    settings: Settings,
    items: list[QuarantineItem],
) -> dict[str, Any]:
    """Persist quarantine list; ensure dispatch stays closed."""
    epoch = load_restored_epoch(settings)
    if epoch is None:
        raise QuarantineError("epoch_missing", "establish_restored_epoch first")
    if epoch.dispatch_open:
        raise QuarantineError("dispatch_open", "cannot quarantine while dispatch already open")
    path = _quarantine_path(settings.state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item.model_dump(mode="json", by_alias=True)) + "\n")
    # Old tokens never become valid via restore.
    updated = epoch.model_copy(update={"legacy_tokens_valid": False, "dispatch_open": False})
    _epoch_path(settings.state_dir).write_text(
        json.dumps(updated.model_dump(mode="json", by_alias=True), indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "quarantined": len(items),
        "dispatchOpen": False,
        "legacyTokensValid": False,
        "sourceMayStillBeOnline": updated.source_may_still_be_online,
    }


def assert_no_legacy_dispatch(settings: Settings, *, intent: str = "new_work") -> dict[str, Any]:
    """Hook for final send paths — restored epoch refuses new work."""
    if intent in {"stop_cancel", "status", "receipt", "audit"}:
        return {"decision": "allow", "intent": intent}
    epoch = load_restored_epoch(settings)
    if epoch is None:
        return {"decision": "allow", "intent": intent, "detail": "no_restored_epoch"}
    if intent == "legacy_replay":
        raise QuarantineError("legacy_replay_forbidden", "old queue/token replay refused")
    if epoch.source_may_still_be_online:
        raise QuarantineError(
            "source_maybe_online",
            "restored target refuses dispatch while source may still be online",
        )
    if not epoch.dispatch_open:
        raise QuarantineError(
            "dispatch_quarantined",
            "restored epoch has dispatch_open=false",
        )
    if epoch.legacy_tokens_valid:
        raise QuarantineError(
            "legacy_tokens_invalid_state",
            "legacy tokens must remain invalid after restore",
        )
    return {"decision": "allow", "intent": intent, "epoch": epoch.deployment_epoch}
