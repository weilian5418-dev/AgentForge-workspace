"""Ledger-backed T0 verifiers — no forged success (D20-09 / D20-12)."""

from __future__ import annotations

from typing import Any


class VerifierError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def verify_message_receipts(receipts: list[dict[str, Any]]) -> dict[str, Any]:
    """Cross-instance receipts must match recipient/version; human forward ≠ automatic."""
    blockers: list[str] = []
    if not receipts:
        blockers.append("no_receipts")
    for r in receipts:
        if r.get("humanForwarded") is True and r.get("countsAsAutomatic") is True:
            blockers.append(f"human_forward_as_auto:{r.get('messageId')}")
        if r.get("status") not in {"delivered", "received", "acked"}:
            blockers.append(f"receipt_incomplete:{r.get('messageId')}:{r.get('status')}")
        if r.get("recipientMismatch") is True:
            blockers.append(f"recipient_mismatch:{r.get('messageId')}")
        if r.get("versionMismatch") is True:
            blockers.append(f"version_mismatch:{r.get('messageId')}")
    return {"ok": len(blockers) == 0, "blockers": blockers, "count": len(receipts)}


def run_independent_review(review: dict[str, Any]) -> dict[str, Any]:
    """Independent reviewer; producer self-check / human-filled JSON rejected."""
    blockers: list[str] = []
    reviewer = review.get("reviewerInstanceId")
    producer = review.get("producerInstanceId")
    if not reviewer:
        blockers.append("missing_reviewer")
    if reviewer and producer and reviewer == producer:
        blockers.append("self_review_forbidden")
    if review.get("parentChildProxy") is True:
        blockers.append("parent_child_proxy_review")
    if review.get("humanFilledJson") is True:
        blockers.append("human_filled_review_json")
    if review.get("modelSelfReportOnly") is True:
        blockers.append("model_self_report_not_review")
    if review.get("userNeedsRevision") is True and review.get("countsAsAgentReview") is True:
        blockers.append("user_needs_revision_as_agent_review")
    if review.get("legalResponder") is False:
        blockers.append("illegal_responder")
    if review.get("bindingFingerprintMatch") is False:
        blockers.append("binding_fingerprint_mismatch")
    findings = review.get("findings") or []
    if not findings:
        blockers.append("no_findings")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "findingCount": len(findings),
        "verdict": review.get("verdict"),
    }


def verify_rework_chain(chain: dict[str, Any]) -> dict[str, Any]:
    """request_changes → ReworkOrder → new candidate → re-check/review."""
    blockers: list[str] = []
    if not chain.get("reworkOrderId"):
        blockers.append("missing_rework_order")
    if chain.get("targetRoleId") != chain.get("originalDeveloperRoleId"):
        blockers.append("rework_not_targeted_to_original_role")
    if not chain.get("newCandidateId"):
        blockers.append("missing_new_candidate")
    if chain.get("newCandidateId") == chain.get("oldCandidateId"):
        blockers.append("same_candidate_after_rework")
    if chain.get("affectedReviewsInvalidated") is not True:
        blockers.append("old_reviews_not_invalidated")
    if chain.get("affectedChecksReran") is not True:
        blockers.append("affected_checks_not_rerun")
    if chain.get("roundsRemaining", -1) < 0:
        blockers.append("rework_rounds_exhausted")
    if chain.get("problemDigestMatch") is False:
        blockers.append("problem_digest_mismatch")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def verify_integration_provenance(integration: dict[str, Any]) -> dict[str, Any]:
    """Released sources only; fixed integrationVersion / tree / manifest."""
    blockers: list[str] = []
    if not integration.get("integrationVersionId"):
        blockers.append("missing_integration_version")
    if integration.get("sourcesReleased") is not True:
        blockers.append("sources_not_released")
    if integration.get("independentWorkspace") is not True:
        blockers.append("integration_workspace_not_independent")
    if not integration.get("contentHash"):
        blockers.append("missing_content_hash")
    if integration.get("dirtySourceOverlay") is True:
        blockers.append("dirty_source_overlay")
    if integration.get("manifestHash") and integration.get("boundManifestHash"):
        if integration["manifestHash"] != integration["boundManifestHash"]:
            blockers.append("manifest_hash_mismatch")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def verify_check_execution(checks: dict[str, Any]) -> dict[str, Any]:
    """collected>0 and not all-skipped; empty/hand-filled passed rejected."""
    blockers: list[str] = []
    collected = int(checks.get("testsCollected") or 0)
    if collected <= 0:
        blockers.append("no_tests_collected")
    if checks.get("allSkipped") is True:
        blockers.append("all_skipped")
    if checks.get("handFilledPassed") is True:
        blockers.append("hand_filled_passed")
    if checks.get("collectionError") is True:
        blockers.append("collection_error")
    exit_code = checks.get("exitCode")
    if exit_code not in (None, 0) and collected > 0 and checks.get("allSkipped") is not True:
        # Non-zero with real failures is a legitimate technical fail — surface as blocker for T0
        blockers.append(f"checks_failed_exit_{exit_code}")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "testsCollected": collected,
    }


def verify_bound_acceptance(acceptance: dict[str, Any]) -> dict[str, Any]:
    """User accept/partial/reject bound to same version/manifest; tech≠user."""
    blockers: list[str] = []
    decision = acceptance.get("userDecision")
    if decision not in {"accept", "partial", "reject"}:
        blockers.append("missing_user_decision")
    if acceptance.get("technicalOutcome") == "failed" and decision == "accept":
        # Accept may still be recorded, but must not rewrite technical failed → success
        if acceptance.get("rewroteTechnicalOutcome") is True:
            blockers.append("accept_rewrote_technical_failed")
    if acceptance.get("manifestHash") != acceptance.get("boundManifestHash"):
        blockers.append("acceptance_manifest_mismatch")
    if acceptance.get("integrationVersionId") != acceptance.get("boundIntegrationVersionId"):
        blockers.append("acceptance_version_mismatch")
    if acceptance.get("revision") != acceptance.get("boundRevision"):
        blockers.append("acceptance_revision_mismatch")
    if acceptance.get("noRealUserDecision") is True:
        blockers.append("no_real_user_decision")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "userDecision": decision,
        "technicalOutcome": acceptance.get("technicalOutcome"),
        "note": "technical passed and user accepted are separate records",
    }


def verify_performance_goals(evidence: dict[str, Any]) -> dict[str, Any]:
    """D18 GoalSet / trial denominator — unmeasured p95 is a gap, not a pass (D20-16)."""
    blockers: list[str] = []
    if evidence.get("measured") is not True:
        blockers.append("goals_unmeasured")
    if evidence.get("exampleReport") is True:
        blockers.append("example_report_not_release_evidence")
    denominator = int(evidence.get("trialDenominator") or 0)
    executed = int(evidence.get("trialsExecuted") or 0)
    if denominator <= 0:
        blockers.append("empty_trial_denominator")
    if executed < denominator:
        blockers.append("incomplete_trial_denominator")
    if evidence.get("unknownCostZeroed") is True:
        blockers.append("unknown_cost_zeroed")
    if evidence.get("p95Seconds") is None and evidence.get("claimedLatencyPass") is True:
        blockers.append("p95_unmeasured_claimed_pass")
    if evidence.get("method") == "not_measured" and evidence.get("claimedLatencyPass") is True:
        blockers.append("not_measured_claimed_pass")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "trialDenominator": denominator,
        "trialsExecuted": executed,
    }


def verify_backup_restore_drill(evidence: dict[str, Any]) -> dict[str, Any]:
    """D19 isolated drill — table 'done' / unmeasured RPO-RTO cannot close OPS-01."""
    blockers: list[str] = []
    if evidence.get("isolatedTarget") is not True:
        blockers.append("not_isolated_restore_target")
    if evidence.get("authorizeRestore") is not True:
        blockers.append("restore_not_authorized")
    if evidence.get("copiedDoneFromTable") is True:
        blockers.append("copied_done_from_table")
    if evidence.get("measured") is not True:
        blockers.append("drill_unmeasured")
    if evidence.get("rpoMeasured") is not True:
        blockers.append("rpo_unmeasured")
    if evidence.get("rtoMeasured") is not True:
        blockers.append("rto_unmeasured")
    if evidence.get("businessDbMutated") is True:
        blockers.append("business_db_mutated")
    status = evidence.get("status")
    if status in {"not_measured", "failed", None}:
        blockers.append(f"drill_status:{status}")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "requirementId": "OPS-01",
    }


def verify_runtime_support(evidence: dict[str, Any]) -> dict[str, Any]:
    """Install/upgrade/pin/component readiness — API-only alive ≠ full support."""
    blockers: list[str] = []
    if evidence.get("apiAliveOnly") is True and evidence.get("claimedFullStackReady") is True:
        blockers.append("api_alive_not_fullstack")
    if evidence.get("staticComponentReadyOnly") is True and evidence.get("claimedRuntimeVerified"):
        blockers.append("static_ready_not_runtime")
    if evidence.get("memoryPinOnly") is True and evidence.get("claimedPersistentPin") is True:
        blockers.append("memory_pin_not_persistent")
    if evidence.get("plannedBackupOnly") is True and evidence.get("claimedBackupProven") is True:
        blockers.append("planned_backup_not_proven")
    if evidence.get("alembicHeadMatch") is not True:
        blockers.append("alembic_head_mismatch")
    if evidence.get("ordinaryUserInstall") is not True and evidence.get("claimedInstallProven"):
        blockers.append("install_not_ordinary_user")
    return {"ok": len(blockers) == 0, "blockers": blockers}
