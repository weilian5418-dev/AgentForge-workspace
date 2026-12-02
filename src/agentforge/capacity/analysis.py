"""Capacity experiment analysis — environment-local boundaries only (D18-14)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def _p95(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * 0.95
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def analyze_capacity_result(result: dict[str, Any]) -> dict[str, Any]:
    samples = result.get("stableLatencySamples") or result.get("latencySamples") or []
    planned = result.get("plannedRequests")
    started = result.get("startedRequests")
    lost = result.get("lostRequests")
    return {
        "experimentId": result.get("experimentId"),
        "layer": (result.get("plan") or {}).get("layer"),
        "loadModel": result.get("loadModel") or (result.get("plan") or {}).get("loadModel"),
        "environment": result.get("environment"),
        "latency": {
            "sampleCount": len(samples),
            "p95Seconds": _p95(samples),
            "method": "raw_sample_quantile" if samples else "not_measured",
        },
        "arrival": {
            "planned": planned,
            "started": started,
            "lost": lost,
        }
        if planned is not None
        else None,
        "concurrency": result.get("concurrency"),
        "successes": result.get("stableSuccesses", result.get("successes")),
        "failures": result.get("stableFailures", result.get("failures")),
        "unfinished": result.get("unfinished", 0),
        "aborted": result.get("aborted", False),
        "abortReason": result.get("abortReason"),
        "verifiedBoundary": {
            "claim": "environment_local_only",
            "extrapolateToThousandsOfAgents": False,
            "realAgentClaimAllowed": bool(result.get("realAgentClaimAllowed")),
        },
        "realAgentClaimAllowed": bool(result.get("realAgentClaimAllowed")),
        "note": ("report concurrency/reject boundaries for this environment/config/workload only"),
    }
