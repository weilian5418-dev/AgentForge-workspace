"""Component health probes — never static ready (D19-05)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal, cast

from agentforge.core.config import Settings
from agentforge.runtime.components import COMPONENT_CATALOG, ComponentState
from agentforge.runtime.instance import (
    InstanceError,
    inspect_process_identity,
    matches_managed_process,
    read_runtime_record,
)
from agentforge.runtime.ownership import classify_component

HealthClass = Literal[
    "ready",
    "not_ready",
    "unsupported",
    "external",
    "unknown",
    "not_implemented",
]


def probe_component_identity(
    component_id: str, *, mode: str, settings: Settings | None = None
) -> dict[str, Any]:
    ownership = classify_component(component_id)
    if ownership == "external":
        return {
            "id": component_id,
            "ownership": ownership,
            "health": "external",
            "identityVerified": False,
            "detail": "external resource — AgentForge must not stop or take over",
        }
    # Managed components: report honest implementation status from catalog.
    spec = next((c for c in COMPONENT_CATALOG if c.id == component_id), None)
    if spec is None:
        return {
            "id": component_id,
            "ownership": ownership,
            "health": "unknown",
            "identityVerified": False,
            "detail": "unknown component id",
        }
    if mode not in {"dev", "local", "hosted"}:
        raise ValueError("mode must be dev, local or hosted")
    config = settings or Settings(run_mode=cast(Literal["dev", "local", "hosted"], mode))
    record = read_runtime_record(config)
    health: HealthClass = "not_ready"
    verified = False
    pid: int | None = None
    key: str | None = None
    detail = "No verified component process registration"
    if component_id == "api" and record is not None:
        verified = matches_managed_process(record)
        pid, key = record.pid, record.process_key
        health = "ready" if verified and record.stage == "running" else "not_ready"
        detail = f"Recorded API process stage={record.stage}; OS identity verified={verified}"
    if component_id in {"graph-driver", "queue-worker"}:
        bindings = worker_identities(config, component_id)
        live = next(
            (
                r
                for r in bindings
                if r["identityVerified"] and r["state"] == "running" and r["heartbeatFresh"]
            ),
            None,
        )
        if live is not None:
            health, verified = "ready", True
            pid, key = live["pid"], live["processKey"]
            detail = "Worker registered in PostgreSQL; OS identity and heartbeat verified"
        elif bindings:
            detail = "Worker registration exists without a fresh running identity"
    commands = {
        "graph-driver": ["agentforge queue work --control", "agentforge driver sweep --once"],
        "queue-worker": ["agentforge queue work"],
    }
    if component_id in {"runner", "adapter-host"}:
        control = probe_component_identity("graph-driver", mode=mode, settings=config)
        if control["health"] == "ready":
            health, verified = "ready", True
            pid, key = control["pid"], control["processKey"]
            detail = "Execution hosted by the verified control worker"
        elif (
            component_id == "runner"
            and record is not None
            and matches_managed_process(record)
            and record.stage == "running"
        ):
            health, verified = "ready", True
            pid, key = record.pid, record.process_key
            detail = "Synchronous Runner hosted by the verified API process"
        else:
            detail = "Execution is embedded in API/control workers; no verified host running"
    return {
        "id": component_id,
        "ownership": ownership,
        "health": health,
        "identityVerified": verified,
        "processKey": key,
        "pid": pid,
        "detail": detail,
        "commands": commands.get(component_id, []),
    }


def worker_identities(settings: Settings, component_id: str) -> list[dict[str, Any]]:
    if component_id not in {"graph-driver", "queue-worker"}:
        return []
    directory = settings.runtime_dir / "components" / component_id
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        if path.name.endswith(".stop.json"):
            continue
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
            if body.get("id") != component_id or body.get("registrationId") != path.stem:
                continue
            pid = int(body["pid"])
            verified = inspect_process_identity(pid, str(body.get("processKey") or "")) is True
            heartbeat = datetime.fromisoformat(body["heartbeatAt"])
            fresh = (
                0 <= (datetime.now(UTC) - heartbeat).total_seconds() <= 15
                and isinstance(body.get("workerId"), int)
                and body["workerId"] > 0
            )
            rows.append({**body, "identityVerified": verified, "heartbeatFresh": fresh})
        except (ValueError, KeyError, OSError, TypeError, InstanceError):
            continue
    return rows


def health_snapshot(mode: str, *, settings: Settings | None = None) -> list[dict[str, Any]]:
    return [
        probe_component_identity(spec.id, mode=mode, settings=settings)
        for spec in COMPONENT_CATALOG
    ]


def map_health_to_state(health: HealthClass) -> ComponentState:
    if health == "ready":
        return "running"
    if health == "external":
        return "external"
    if health == "not_implemented":
        return "not_implemented"
    return "unhealthy"
