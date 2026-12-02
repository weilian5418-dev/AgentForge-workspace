"""Versioned alert rules — missing samples are unknown, not cleared (D18-10)."""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from agentforge.observability.collectors import get_collector_snapshot
from agentforge.observability.slis import reference_goal_set

AlertState = Literal["firing", "acked", "resolved", "unknown"]


@dataclass(frozen=True)
class AlertRule:
    rule_id: str
    rule_version: str
    signal: str
    threshold: float
    for_duration_seconds: float
    severity: Literal["info", "warning", "critical"]
    owner: str
    runbook_ref: str
    hysteresis: float = 0.0
    compare: Literal["gt", "lt"] = "gt"


@dataclass
class AlertInstance:
    alert_id: str
    fingerprint: str
    rule: AlertRule
    state: AlertState
    signal_value: float | None
    started_at_monotonic: float
    updated_at_monotonic: float
    ack_by: str | None = None
    detail: str | None = None
    fire_count: int = 1


REFERENCE_RULES: tuple[AlertRule, ...] = (
    AlertRule(
        rule_id="oldest_queue_wait",
        rule_version="reference-draft-v1",
        signal="queue_oldest_wait_seconds",
        threshold=60.0,
        for_duration_seconds=30.0,
        severity="warning",
        owner="platform-ops",
        runbook_ref="docs/runbooks/queue-wait.md",
        compare="gt",
    ),
    AlertRule(
        rule_id="outbox_delay",
        rule_version="reference-draft-v1",
        signal="outbox_oldest_ready_seconds",
        threshold=10.0,
        for_duration_seconds=15.0,
        severity="warning",
        owner="platform-ops",
        runbook_ref="docs/runbooks/outbox-delay.md",
        compare="gt",
    ),
    AlertRule(
        rule_id="disk_free_low",
        rule_version="reference-draft-v1",
        signal="disk_free_ratio",
        threshold=0.15,
        for_duration_seconds=10.0,
        severity="critical",
        owner="platform-ops",
        runbook_ref="docs/runbooks/disk-pressure.md",
        compare="lt",
    ),
)

_LOCK = threading.Lock()
_INSTANCES: dict[str, AlertInstance] = {}
_PENDING_SINCE: dict[str, float] = {}
_MAX_INSTANCES = 200


def _fingerprint(rule: AlertRule) -> str:
    raw = f"{rule.rule_id}:{rule.rule_version}:{rule.signal}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _crossed(rule: AlertRule, value: float) -> bool:
    if rule.compare == "gt":
        return value > rule.threshold
    return value < rule.threshold


def _cleared(rule: AlertRule, value: float) -> bool:
    if rule.compare == "gt":
        return value <= (rule.threshold - rule.hysteresis)
    return value >= (rule.threshold + rule.hysteresis)


def evaluate_alert_rules(
    *,
    rules: tuple[AlertRule, ...] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Evaluate against collector snapshot. Missing signal → unknown, not resolved."""
    snap = get_collector_snapshot()
    clock = now if now is not None else time.perf_counter()
    active_rules = rules or REFERENCE_RULES
    results: list[dict[str, Any]] = []

    with _LOCK:
        # Bound storm
        if len(_INSTANCES) > _MAX_INSTANCES:
            oldest = sorted(_INSTANCES.values(), key=lambda a: a.updated_at_monotonic)[
                : len(_INSTANCES) - _MAX_INSTANCES
            ]
            for item in oldest:
                if item.state != "firing":
                    _INSTANCES.pop(item.fingerprint, None)

        for rule in active_rules:
            fp = _fingerprint(rule)
            value: float | None = None
            if snap is not None:
                value = getattr(snap, rule.signal, None)
            if value is None:
                # Missing sample → unknown (never treat as 0 and auto-resolve)
                existing = _INSTANCES.get(fp)
                if existing and existing.state == "firing":
                    existing.state = "unknown"
                    existing.detail = "signal_unmeasured"
                    existing.updated_at_monotonic = clock
                    results.append(_serialize(existing))
                else:
                    results.append(
                        {
                            "fingerprint": fp,
                            "ruleId": rule.rule_id,
                            "state": "unknown",
                            "signalValue": None,
                            "detail": "signal_unmeasured"
                            if snap is None or snap.collector_ok
                            else "collector_failed",
                        }
                    )
                _PENDING_SINCE.pop(fp, None)
                continue

            if _crossed(rule, float(value)):
                since = _PENDING_SINCE.setdefault(fp, clock)
                if clock - since >= rule.for_duration_seconds:
                    existing = _INSTANCES.get(fp)
                    if existing is None:
                        existing = AlertInstance(
                            alert_id="alrt_" + uuid.uuid4().hex,
                            fingerprint=fp,
                            rule=rule,
                            state="firing",
                            signal_value=float(value),
                            started_at_monotonic=clock,
                            updated_at_monotonic=clock,
                        )
                        _INSTANCES[fp] = existing
                    else:
                        if existing.state in {"resolved", "acked"}:
                            existing.state = "firing"
                            existing.fire_count += 1
                        existing.signal_value = float(value)
                        existing.updated_at_monotonic = clock
                        existing.detail = None
                    results.append(_serialize(existing))
                else:
                    results.append(
                        {
                            "fingerprint": fp,
                            "ruleId": rule.rule_id,
                            "state": "pending",
                            "signalValue": float(value),
                            "forRemainingSeconds": rule.for_duration_seconds - (clock - since),
                        }
                    )
            else:
                _PENDING_SINCE.pop(fp, None)
                existing = _INSTANCES.get(fp)
                if existing and existing.state in {"firing", "unknown", "acked"}:
                    if _cleared(rule, float(value)):
                        existing.state = "resolved"
                        existing.signal_value = float(value)
                        existing.updated_at_monotonic = clock
                        results.append(_serialize(existing))
                    else:
                        results.append(_serialize(existing))
                else:
                    results.append(
                        {
                            "fingerprint": fp,
                            "ruleId": rule.rule_id,
                            "state": "ok",
                            "signalValue": float(value),
                        }
                    )
    return results


def ack_alert(*, fingerprint: str, actor_ref: str) -> dict[str, Any]:
    with _LOCK:
        inst = _INSTANCES.get(fingerprint)
        if inst is None:
            raise KeyError(fingerprint)
        if inst.state not in {"firing", "unknown"}:
            return _serialize(inst)
        inst.state = "acked"
        inst.ack_by = actor_ref
        inst.updated_at_monotonic = time.perf_counter()
        return _serialize(inst)


def list_alerts() -> list[dict[str, Any]]:
    with _LOCK:
        return [_serialize(a) for a in _INSTANCES.values()]


def _serialize(inst: AlertInstance) -> dict[str, Any]:
    return {
        "alertId": inst.alert_id,
        "fingerprint": inst.fingerprint,
        "ruleId": inst.rule.rule_id,
        "ruleVersion": inst.rule.rule_version,
        "state": inst.state,
        "severity": inst.rule.severity,
        "signal": inst.rule.signal,
        "signalValue": inst.signal_value,
        "owner": inst.rule.owner,
        "runbookRef": inst.rule.runbook_ref,
        "ackBy": inst.ack_by,
        "detail": inst.detail,
        "fireCount": inst.fire_count,
        "goalSetVersion": reference_goal_set().goal_set_version,
    }


def reset_alerts_for_tests() -> None:
    with _LOCK:
        _INSTANCES.clear()
        _PENDING_SINCE.clear()
