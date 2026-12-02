"""Pure cleanup preview — never marks candidates or deletes (D18-16)."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.lifecycle import (
    CleanupItemView,
    CleanupPreviewView,
    ReferenceCoverage,
)
from agentforge.lifecycle.pins import pinned_hashes
from agentforge.lifecycle.references import (
    DEFAULT_REFERENCE_REGISTRY,
    ReferenceProviderRegistry,
    validate_reference_coverage,
)
from agentforge.lifecycle.retention import DEFAULT_POLICY_VERSION, retention_policy
from agentforge.queries.authorization import AuthenticatedPrincipal


class CleanupPlanError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _hash_preview(body: dict[str, Any]) -> str:
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def preview_cleanup(
    session: Session | None,
    principal: AuthenticatedPrincipal,
    *,
    policy_version: str = DEFAULT_POLICY_VERSION,
    scope: str = "platform_derived",
    registry: ReferenceProviderRegistry | None = None,
    object_hashes: list[str] | None = None,
) -> CleanupPreviewView:
    """Read-only preview. May persist the preview record, but must not mutate gc_marked_at."""
    if not principal.credential_id:
        raise CleanupPlanError("unauthorized", "principal required")
    if "deny_cleanup" in principal.scopes:
        raise CleanupPlanError("forbidden", "cleanup preview denied")

    registry = registry or DEFAULT_REFERENCE_REGISTRY
    coverage_info = validate_reference_coverage(registry)
    coverage: ReferenceCoverage = "incomplete"
    live: set[str] = set()
    gaps: list[str] = list(coverage_info["missingProviders"])

    if session is not None and coverage_info["physicalSweepAllowed"]:
        live, coverage, err = registry.collect_live_roots(session)
        gaps.extend(err)
    elif session is None:
        coverage = "incomplete"
        gaps.append("no_session")
    else:
        coverage = "incomplete"

    pins = pinned_hashes(session)
    _ = retention_policy(policy_version)
    items: list[CleanupItemView] = []

    # Enumerate content objects when session available; else use provided hashes.
    hashes: list[str] = []
    if object_hashes is not None:
        hashes = list(object_hashes)
    elif session is not None:
        from agentforge.storage.models import ContentObjectRow

        hashes = [row.content_hash for row in session.scalars(select(ContentObjectRow)).all()]

    for h in hashes:
        reasons: list[str] = []
        decision: str
        if h in pins:
            decision = "protected"
            reasons.append("backup_pin" if h in pins else "read_pin")
        elif coverage != "complete":
            decision = "needs_review"
            reasons.append("reference_provider_missing_or_incomplete")
        elif h in live:
            decision = "protected"
            reasons.append("live_reference")
        else:
            decision = "needs_review" if scope != "platform_derived" else "delete_candidate"
            if decision == "delete_candidate":
                reasons.append("unreferenced_under_complete_coverage")
            else:
                reasons.append("scope_not_platform_derived")
        items.append(
            CleanupItemView(
                resource_kind="object",
                object_hash=h,
                decision=decision,  # type: ignore[arg-type]
                reasons=reasons,
            )
        )

    # Always include a documentation-style needs_review when coverage incomplete
    if coverage != "complete" and not any(i.decision == "needs_review" for i in items):
        items.append(
            CleanupItemView(
                resource_kind="derived_generation",
                resource_id="coverage_gate",
                decision="needs_review",
                reasons=["reference_provider_missing"],
            )
        )

    physical = coverage == "complete" and not gaps
    body = {
        "policyVersion": policy_version,
        "scope": scope,
        "coverage": coverage,
        "items": [i.model_dump(mode="json", by_alias=True) for i in items],
        "physicalDeleteAllowed": physical,
        "dryRun": True,
    }
    preview_hash = _hash_preview(body)
    return CleanupPreviewView(
        preview_id="cprev_" + uuid.uuid4().hex,
        preview_hash=preview_hash,
        dry_run=True,
        policy_version=policy_version,
        physical_delete_allowed=physical,
        reference_coverage=coverage,
        items=items,
        candidate_state_mutated=False,
    )


def approve_cleanup(
    preview: CleanupPreviewView,
    *,
    preview_hash: str,
    approve: bool,
    allow_physical_delete: bool,
    actor_ref: str,
) -> dict[str, Any]:
    _ = actor_ref
    if not approve:
        raise CleanupPlanError("not_authorized", "approve=true required")
    if preview.preview_hash != preview_hash:
        raise CleanupPlanError("stale_preview", "previewHash mismatch — re-preview required")
    if allow_physical_delete and not preview.physical_delete_allowed:
        raise CleanupPlanError(
            "physical_delete_forbidden",
            "coverage incomplete or policy forbids physical delete",
        )
    return {
        "previewId": preview.preview_id,
        "previewHash": preview.preview_hash,
        "approved": True,
        "allowPhysicalDelete": allow_physical_delete and preview.physical_delete_allowed,
        "policy": retention_policy(preview.policy_version),
    }
