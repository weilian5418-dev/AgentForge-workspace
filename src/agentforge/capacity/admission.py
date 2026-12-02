"""Resource backpressure — stop new work, keep stop/cancel (D18-10)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from agentforge.core.config import Settings
from agentforge.observability.collectors import get_collector_snapshot, refresh_collector_snapshot
from agentforge.observability.slis import reference_goal_set
from agentforge.runtime.control import Admission, admits_new_work, read_admission

Decision = Literal["admit", "queue", "reject", "control_only"]


@dataclass(frozen=True)
class ResourceAdmissionResult:
    decision: Decision
    reasons: tuple[str, ...]
    policy_version: str
    platform_admission: Admission
    allows_stop_cancel: bool
    snapshot: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reasons": list(self.reasons),
            "policyVersion": self.policy_version,
            "platformAdmission": self.platform_admission,
            "allowsStopCancel": self.allows_stop_cancel,
            "snapshot": self.snapshot,
            "note": "low disk / pool / queue pressure rejects new dispatch; never auto-deletes user files",
        }


POLICY_VERSION = "resource-admission-v1"


def evaluate_resource_admission(
    settings: Settings,
    *,
    intent: Literal["new_work", "stop_cancel", "status"] = "new_work",
    force_refresh: bool = False,
) -> ResourceAdmissionResult:
    """Fail closed on unknown high-risk new dispatch when collector is stale."""
    goals = reference_goal_set()
    disk_threshold = float(goals.thresholds.disk_free_alert_ratio or 0.15)
    queue_threshold = float(goals.thresholds.oldest_queue_alert_seconds or 60)
    outbox_threshold = float(goals.thresholds.outbox_delay_alert_seconds or 10)

    platform = read_admission(settings)
    if force_refresh or get_collector_snapshot() is None:
        refresh_collector_snapshot(state_dir=Path(settings.state_dir), force=True)
    snap = get_collector_snapshot()
    snap_dict = snap.as_gauge_dict() if snap else {"collector_ok": False}
    reasons: list[str] = []

    # Control paths always allowed.
    if intent == "stop_cancel":
        return ResourceAdmissionResult(
            decision="control_only",
            reasons=("stop_cancel_priority",),
            policy_version=POLICY_VERSION,
            platform_admission=platform,
            allows_stop_cancel=True,
            snapshot=snap_dict,
        )
    if intent == "status":
        return ResourceAdmissionResult(
            decision="admit",
            reasons=("status_read",),
            policy_version=POLICY_VERSION,
            platform_admission=platform,
            allows_stop_cancel=True,
            snapshot=snap_dict,
        )

    if not admits_new_work(platform):
        reasons.append(f"platform_admission={platform}")
        return ResourceAdmissionResult(
            decision="reject",
            reasons=tuple(reasons),
            policy_version=POLICY_VERSION,
            platform_admission=platform,
            allows_stop_cancel=True,
            snapshot=snap_dict,
        )

    if snap is None or not snap.collector_ok:
        reasons.append("collector_unknown_fail_closed_for_new_work")
        return ResourceAdmissionResult(
            decision="reject",
            reasons=tuple(reasons),
            policy_version=POLICY_VERSION,
            platform_admission=platform,
            allows_stop_cancel=True,
            snapshot=snap_dict,
        )

    if snap.disk_free_ratio is not None and snap.disk_free_ratio < disk_threshold:
        reasons.append(f"disk_free_ratio={snap.disk_free_ratio:.4f}<{disk_threshold}")
    if (
        snap.queue_oldest_wait_seconds is not None
        and snap.queue_oldest_wait_seconds > queue_threshold
    ):
        reasons.append(f"queue_oldest_wait={snap.queue_oldest_wait_seconds:.1f}>{queue_threshold}")
    if (
        snap.outbox_oldest_ready_seconds is not None
        and snap.outbox_oldest_ready_seconds > outbox_threshold
    ):
        reasons.append(f"outbox_delay={snap.outbox_oldest_ready_seconds:.1f}>{outbox_threshold}")

    if reasons:
        # Queue vs reject: sustained pressure rejects new work; does not delete files.
        return ResourceAdmissionResult(
            decision="reject",
            reasons=tuple(reasons),
            policy_version=POLICY_VERSION,
            platform_admission=platform,
            allows_stop_cancel=True,
            snapshot=snap_dict,
        )

    return ResourceAdmissionResult(
        decision="admit",
        reasons=("ok",),
        policy_version=POLICY_VERSION,
        platform_admission=platform,
        allows_stop_cancel=True,
        snapshot=snap_dict,
    )
