from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agentforge.contracts.templates import TemplateRoleBlueprint
from agentforge.templates.matching import (
    CapabilityFact,
    explain_candidate_rejection,
    match_role_candidates,
)


def _fact(**overrides: object) -> CapabilityFact:
    now = datetime.now(UTC)
    base = {
        "profile_id": "prof_1",
        "product_id": "product_x",
        "adapter_id": "adapter_x",
        "adapter_version": "1",
        "environment_id": "env_1",
        "config_version": "v1",
        "config_hash": "hash_1",
        "auth_status": "authenticated",
        "check_id": "chk_1",
        "checked_at": now,
        "valid_until": now + timedelta(hours=12),
        "supported": frozenset({"createSession", "workspaceBinding", "stopConfirmation"}),
        "unknown": frozenset(),
        "unsupported": frozenset(),
        "failed": frozenset(),
    }
    base.update(overrides)
    return CapabilityFact(**base)  # type: ignore[arg-type]


def _role() -> TemplateRoleBlueprint:
    return TemplateRoleBlueprint(
        id="implementer",
        responsibilities="implement",
        required_capabilities=["createSession", "workspaceBinding", "stopConfirmation"],
        read_scopes=["src/"],
        write_scopes=["src/"],
        independent_review=False,
    )


def test_match_accepts_current_evidence() -> None:
    role = _role()
    fact = _fact()
    assert explain_candidate_rejection(role, fact) == []
    matches = match_role_candidates([role], [fact])
    assert any(m.accepted and m.profile_id == "prof_1" for m in matches)


def test_match_rejects_stale_unknown_and_missing() -> None:
    role = _role()
    stale = _fact(checked_at=datetime.now(UTC) - timedelta(hours=25))
    assert "evidence_stale" in explain_candidate_rejection(role, stale)

    unknown = _fact(supported=frozenset({"createSession"}), unknown=frozenset({"workspaceBinding"}))
    reasons = explain_candidate_rejection(role, unknown)
    assert "capability_unknown" in reasons or "capability_missing" in reasons

    empty = match_role_candidates([role], [])
    assert empty[0].reason_codes == ("no_capability_evidence",)
