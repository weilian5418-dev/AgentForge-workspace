"""Match template role requirements to current capability evidence (recommend only)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.templates import TemplateRoleBlueprint
from agentforge.storage.models import AgentInstallationRow, AgentProfileRow, CapabilityCheckRow


@dataclass(frozen=True, slots=True)
class CapabilityFact:
    profile_id: str
    product_id: str
    adapter_id: str
    adapter_version: str
    environment_id: str
    config_version: str
    config_hash: str
    auth_status: str
    check_id: str
    checked_at: datetime
    valid_until: datetime | None
    supported: frozenset[str]
    unknown: frozenset[str]
    unsupported: frozenset[str]
    failed: frozenset[str]


@dataclass(frozen=True, slots=True)
class RoleMatchCandidate:
    role_id: str
    profile_id: str
    accepted: bool
    reason_codes: tuple[str, ...]
    evidence_check_id: str | None
    config_hash: str | None


def load_capability_facts(
    session: Session, *, environment_id: str | None = None
) -> list[CapabilityFact]:
    """Read already-recorded evidence only — never discover/login/validate here."""
    profiles = list(session.scalars(select(AgentProfileRow)).all())
    facts: list[CapabilityFact] = []
    now = datetime.now(UTC)
    for profile in profiles:
        installation = session.get(AgentInstallationRow, profile.installation_id)
        if installation is None:
            continue
        if environment_id is not None and installation.environment_id != environment_id:
            continue
        check = (
            session.get(CapabilityCheckRow, profile.last_validation_id)
            if profile.last_validation_id
            else None
        )
        if check is None or check.checked_at is None:
            continue
        supported: set[str] = set()
        unknown: set[str] = set()
        unsupported: set[str] = set()
        failed: set[str] = set()
        for row in check.results or []:
            capability = row.get("capability")
            support = row.get("support")
            if not isinstance(capability, str):
                continue
            if support == "supported":
                supported.add(capability)
            elif support == "unknown":
                unknown.add(capability)
            elif support == "unsupported":
                unsupported.add(capability)
            elif support == "failed":
                failed.add(capability)
            else:
                unknown.add(capability)
        facts.append(
            CapabilityFact(
                profile_id=profile.id,
                product_id=installation.product_id,
                adapter_id=profile.adapter_id,
                adapter_version=profile.adapter_version,
                environment_id=installation.environment_id,
                config_version=profile.config_version,
                config_hash=profile.config_hash,
                auth_status=profile.auth_status,
                check_id=check.id,
                checked_at=check.checked_at
                if check.checked_at.tzinfo
                else check.checked_at.replace(tzinfo=UTC),
                valid_until=check.valid_until,
                supported=frozenset(supported),
                unknown=frozenset(unknown),
                unsupported=frozenset(unsupported),
                failed=frozenset(failed),
            )
        )
    _ = now
    return facts


def explain_candidate_rejection(role: TemplateRoleBlueprint, fact: CapabilityFact) -> list[str]:
    reasons: list[str] = []
    now = datetime.now(UTC)
    if fact.auth_status != "authenticated":
        reasons.append("auth_invalid")
    if fact.checked_at > now or now - fact.checked_at > timedelta(hours=24):
        reasons.append("evidence_stale")
    if fact.valid_until is not None and fact.valid_until <= now:
        reasons.append("evidence_expired")
    required = set(role.required_capabilities)
    if required & fact.failed:
        reasons.append("capability_failed")
    if required & fact.unsupported:
        reasons.append("capability_unsupported")
    if required & fact.unknown:
        reasons.append("capability_unknown")
    if not required <= fact.supported:
        missing = sorted(required - fact.supported)
        if missing:
            reasons.append("capability_missing")
    return reasons


def match_role_candidates(
    roles: list[TemplateRoleBlueprint],
    facts: list[CapabilityFact],
) -> list[RoleMatchCandidate]:
    """Recommend only — does not create RoleAssignment rows."""
    out: list[RoleMatchCandidate] = []
    for role in roles:
        matched_any = False
        for fact in facts:
            reasons = explain_candidate_rejection(role, fact)
            accepted = not reasons
            if accepted:
                matched_any = True
            out.append(
                RoleMatchCandidate(
                    role_id=role.id,
                    profile_id=fact.profile_id,
                    accepted=accepted,
                    reason_codes=tuple(reasons) if reasons else ("ok",),
                    evidence_check_id=fact.check_id if accepted else None,
                    config_hash=fact.config_hash if accepted else None,
                )
            )
        if not facts:
            out.append(
                RoleMatchCandidate(
                    role_id=role.id,
                    profile_id="",
                    accepted=False,
                    reason_codes=("no_capability_evidence",),
                    evidence_check_id=None,
                    config_hash=None,
                )
            )
        elif not matched_any:
            # Keep explicit per-profile rejections already appended.
            pass
    return out


def match_report_as_json(candidates: list[RoleMatchCandidate]) -> list[dict[str, Any]]:
    return [
        {
            "roleId": item.role_id,
            "profileId": item.profile_id or None,
            "accepted": item.accepted,
            "reasonCodes": list(item.reason_codes),
            "evidenceCheckId": item.evidence_check_id,
            "configHash": item.config_hash,
        }
        for item in candidates
    ]
