"""Capacity workload runners — open-loop short API vs concurrency roles (D18-14)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from agentforge.capacity.environment import capture_environment_manifest
from agentforge.capacity.workloads import plan_capacity_experiment

RequestFn = Callable[[], tuple[bool, float]]


def run_arrival_workload(
    *,
    plan: dict[str, Any],
    request_fn: RequestFn,
    wall_clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Open-loop arrival-rate load: planned starts continue even if service slows."""
    if plan.get("loadModel") != "open_loop_arrival_rate":
        raise ValueError("run_arrival_workload requires open_loop_arrival_rate plan")
    rate = float(plan["arrivalRatePerSecond"] or 1.0)
    windows = plan["windows"]
    warmup = float(windows["warmupSeconds"])
    stable = float(windows["stableSeconds"])
    cooldown = float(windows["cooldownSeconds"])
    abort = plan.get("abort") or {}
    max_wall = float(abort.get("maxWallSeconds") or 600)

    now = wall_clock or time.perf_counter
    t0 = now()
    interval = 1.0 / rate if rate > 0 else 1.0
    planned = 0
    started = 0
    lost = 0
    successes = 0
    failures = 0
    latencies: list[float] = []
    aborted = False
    abort_reason: str | None = None

    next_at = t0
    end_at = t0 + warmup + stable + cooldown
    stable_start = t0 + warmup
    stable_end = stable_start + stable

    while now() < end_at:
        if now() - t0 > max_wall:
            aborted = True
            abort_reason = "maxWallSeconds"
            break
        clock = now()
        if clock + 0.0001 < next_at:
            # Busy-wait briefly without coordinated omission: schedule stays open-loop.
            time.sleep(min(0.001, next_at - clock))
            continue
        planned += 1
        next_at += interval
        if now() - t0 > max_wall:
            lost += 1
            aborted = True
            abort_reason = "maxWallSeconds"
            break
        started += 1
        in_stable = stable_start <= now() <= stable_end
        ok, latency = request_fn()
        if in_stable:
            latencies.append(latency)
            if ok:
                successes += 1
            else:
                failures += 1

    return {
        "experimentId": "cap_" + uuid.uuid4().hex,
        "plan": plan,
        "environment": capture_environment_manifest(),
        "plannedRequests": planned,
        "startedRequests": started,
        "lostRequests": lost,
        "stableSuccesses": successes,
        "stableFailures": failures,
        "stableLatencySamples": latencies,
        "aborted": aborted,
        "abortReason": abort_reason,
        "coordinatedOmissionMitigation": "open_loop_schedule",
        "realAgentClaimAllowed": False,
    }


def run_role_concurrency_workload(
    *,
    plan: dict[str, Any],
    role_tick: Callable[[int], tuple[bool, float]],
) -> dict[str, Any]:
    """Closed-loop concurrency for long agent-like tasks — not mixed with arrival metrics."""
    if plan.get("loadModel") != "closed_loop_concurrency":
        raise ValueError("run_role_concurrency_workload requires closed_loop_concurrency")
    concurrency = int(plan.get("concurrency") or 1)
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    windows = plan["windows"]
    stable = float(windows["stableSeconds"])
    abort = plan.get("abort") or {}
    max_wall = float(abort.get("maxWallSeconds") or 600)
    t0 = time.perf_counter()
    successes = 0
    failures = 0
    unfinished = 0
    latencies: list[float] = []
    # Sequential simulation of concurrent slots for unit/host safety (no thread storm).
    slots = list(range(concurrency))
    while time.perf_counter() - t0 < stable:
        if time.perf_counter() - t0 > max_wall:
            unfinished += len(slots)
            break
        for slot in slots:
            ok, latency = role_tick(slot)
            latencies.append(latency)
            if ok:
                successes += 1
            else:
                failures += 1
            if time.perf_counter() - t0 >= stable:
                break
    return {
        "experimentId": "cap_" + uuid.uuid4().hex,
        "plan": plan,
        "environment": capture_environment_manifest(),
        "concurrency": concurrency,
        "successes": successes,
        "failures": failures,
        "unfinished": unfinished,
        "latencySamples": latencies,
        "loadModel": "closed_loop_concurrency",
        "note": "do not mix these latencies with open-loop arrival-rate SLIs",
        "realAgentClaimAllowed": bool(plan.get("realAgentClaimAllowed")),
    }


def default_control_plane_plan() -> dict[str, Any]:
    return plan_capacity_experiment(
        layer="control_plane",
        name="control-plane-synth-v1",
        arrival_rate_per_second=20.0,
        historical_runs=100,
        business_events=100_000,
        warmup_seconds=1.0,
        stable_seconds=2.0,
        cooldown_seconds=0.5,
    )
