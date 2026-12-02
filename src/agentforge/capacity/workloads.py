"""Layered capacity workloads (D18-14)."""

from __future__ import annotations

from typing import Any, Literal

WorkloadLayer = Literal["control_plane", "real_product", "mixed_fault"]


def plan_capacity_experiment(
    *,
    layer: WorkloadLayer,
    name: str,
    arrival_rate_per_second: float | None = None,
    concurrency: int | None = None,
    historical_runs: int = 100,
    business_events: int = 100_000,
    warmup_seconds: float = 5.0,
    stable_seconds: float = 30.0,
    cooldown_seconds: float = 5.0,
    abort: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if layer == "control_plane":
        if arrival_rate_per_second is None:
            arrival_rate_per_second = 10.0
        model = "open_loop_arrival_rate"
    elif layer == "real_product":
        if concurrency is None:
            concurrency = 1
        model = "closed_loop_concurrency"
        arrival_rate_per_second = None
    else:
        model = "mixed_fault_injection"
        concurrency = concurrency or 1

    abort = abort or {
        "maxCpuRatio": 0.95,
        "minDiskFreeRatio": 0.10,
        "maxWallSeconds": 600,
        "fillSystemDisk": False,
    }
    if abort.get("fillSystemDisk"):
        raise ValueError("filling the system disk is forbidden")

    return {
        "name": name,
        "layer": layer,
        "loadModel": model,
        "arrivalRatePerSecond": arrival_rate_per_second,
        "concurrency": concurrency,
        "historicalRunsTarget": historical_runs,
        "businessEventsTarget": business_events,
        "windows": {
            "warmupSeconds": warmup_seconds,
            "stableSeconds": stable_seconds,
            "cooldownSeconds": cooldown_seconds,
        },
        "abort": abort,
        "realAgentClaimAllowed": layer == "real_product",
        "note": (
            "control_plane results must not be labeled as N real agents; "
            "metrics from open-loop vs concurrency models are not interchangeable"
        ),
    }
