"""Template reuse / reassignment verifiers (D20-14 / FR-15)."""

from __future__ import annotations

from typing import Any


def verify_template_reuse(evidence: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if evidence.get("v3Document") is not True and evidence.get("migrationProposal") is not True:
        blockers.append("template_not_v3_or_migration")
    if evidence.get("contentHash") is None:
        blockers.append("missing_template_content_hash")
    if evidence.get("crossEnvironmentReuse") is True:
        if evidence.get("reauthorized") is not True:
            blockers.append("reuse_without_reauthorization")
        if evidence.get("oldSessionInherited") is True:
            blockers.append("old_session_inherited")
        if evidence.get("oldCredentialInherited") is True:
            blockers.append("old_credential_inherited")
        if evidence.get("oldGrantInherited") is True:
            blockers.append("old_grant_inherited")
    if evidence.get("safeExport") is False:
        blockers.append("unsafe_export")
    if evidence.get("oldScopeHashSelfAttestsCurrent") is True:
        blockers.append("old_scope_hash_self_attest")
    return {"ok": len(blockers) == 0, "blockers": blockers, "requirementId": "FR-15"}
