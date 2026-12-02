"""Retrieval handoff verifiers (D20-14)."""

from __future__ import annotations

from typing import Any


def verify_authorized_context_handoff(evidence: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if evidence.get("httpHit") is not True:
        blockers.append("retrieval_http_not_hit")
    if evidence.get("crossProcessFragment") is not True:
        blockers.append("cross_process_fragment_missing")
    if evidence.get("currentScopeBound") is not True:
        blockers.append("handoff_scope_unbound")
    if evidence.get("oldScopeReused") is True:
        blockers.append("old_scope_reused")
    if evidence.get("unauthorizedExpansion") is True:
        blockers.append("unauthorized_context_expansion")
    if evidence.get("naBecauseT0Unused") is True:
        blockers.append("retrieval_cannot_na_because_t0_unused")
    return {"ok": len(blockers) == 0, "blockers": blockers}
