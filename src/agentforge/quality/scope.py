"""Release scope freeze and optional-exclusion validation (D20-01)."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from agentforge.contracts.quality import ReleaseScope, RequirementSpec, ScopeDecision
from agentforge.quality.requirements import (
    ALWAYS_REQUIRED_IDS,
    OPTIONAL_BE13,
    build_requirement_catalog,
    requirement_by_id,
)


class ScopeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_requirement_baseline() -> dict[str, Any]:
    catalog = build_requirement_catalog()
    body = {
        "requirements": [r.model_dump(mode="json", by_alias=True) for r in catalog],
        "alwaysRequired": sorted(ALWAYS_REQUIRED_IDS),
        "optionalWhenDisabled": [OPTIONAL_BE13.requirement_id],
    }
    return {
        "baselineHash": _hash(body),
        "requirements": catalog,
        "count": len(catalog),
    }


def validate_optional_exclusions(
    *,
    disabled_optional: list[str],
    decisions: list[ScopeDecision],
    treat_pptx_optional: bool = False,
    treat_native_unsupported_as_na: bool = False,
    count_builtin_as_external_products: int = 0,
) -> None:
    catalog = requirement_by_id()
    if treat_pptx_optional:
        raise ScopeError("pptx_required", "FR-10 PPTX cannot be marked optional")
    if treat_native_unsupported_as_na:
        raise ScopeError(
            "native_not_na",
            "FR-26 native approval unsupported must stay blocked/needs_verification, not N/A",
        )
    if count_builtin_as_external_products >= 2:
        raise ScopeError(
            "builtin_not_dual_product",
            "two builtin executors do not satisfy FR-06 dual external products",
        )
    for rid in disabled_optional:
        spec = catalog.get(rid)
        if spec is None:
            raise ScopeError("unknown_requirement", f"unknown id {rid}")
        if spec.required and not spec.optional_when_disabled:
            raise ScopeError("cannot_disable_required", f"{rid} is required")
        if not spec.optional_when_disabled:
            raise ScopeError("not_optional", f"{rid} cannot be disabled via optional exclusion")
        # Require an explicit decision record
        if not any(d.requirement_id == rid and d.action == "exclude_optional" for d in decisions):
            raise ScopeError(
                "missing_scope_decision",
                f"disabling {rid} requires verified ScopeDecision",
            )


def freeze_release_scope(
    *,
    support_combos: list[str] | None = None,
    disable_be13: bool = True,
    decisions: list[ScopeDecision] | None = None,
    known_limitations: list[str] | None = None,
    omit_fr_ids: list[str] | None = None,
) -> ReleaseScope:
    baseline = load_requirement_baseline()
    catalog: list[RequirementSpec] = baseline["requirements"]
    if omit_fr_ids:
        raise ScopeError("cannot_omit_fr", f"refusing to drop required FR: {omit_fr_ids}")

    decisions = list(decisions or [])
    disabled: list[str] = []
    enabled: list[str] = []
    if disable_be13:
        if not any(d.requirement_id == "BE-13" for d in decisions):
            decisions.append(
                ScopeDecision(
                    decision_id="sdec_" + uuid.uuid4().hex,
                    requirement_id="BE-13",
                    action="exclude_optional",
                    approver_ref="scope_default",
                    reason="builtin executor not enabled for this release scope",
                )
            )
        disabled.append("BE-13")
    else:
        enabled.append("BE-13")

    validate_optional_exclusions(disabled_optional=disabled, decisions=decisions)

    req_ids = [r.requirement_id for r in catalog]
    # Ensure all always-required present
    missing = ALWAYS_REQUIRED_IDS - set(req_ids)
    if missing:
        raise ScopeError("baseline_incomplete", f"missing required ids: {sorted(missing)}")

    body = {
        "baselineHash": baseline["baselineHash"],
        "requirementIds": req_ids,
        "disabledOptional": disabled,
        "enabledOptional": enabled,
        "supportCombos": support_combos or [],
        "decisions": [d.model_dump(mode="json", by_alias=True) for d in decisions],
    }
    scope_hash = _hash(body)
    for d in decisions:
        if d.new_scope_hash is None:
            d.new_scope_hash = scope_hash

    return ReleaseScope(
        scope_id="scope_" + uuid.uuid4().hex,
        scope_hash=scope_hash,
        baseline_hash=baseline["baselineHash"],
        requirement_ids=req_ids,
        enabled_optional=enabled,
        disabled_optional=disabled,
        support_combos=list(support_combos or []),
        decisions=decisions,
        known_limitations=list(known_limitations or []),
    )
