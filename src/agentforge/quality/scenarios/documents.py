"""Document delivery scenario verifiers (D20-14 / FR-09 / FR-10)."""

from __future__ import annotations

from typing import Any


def verify_markdown_delivery(evidence: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if evidence.get("artifactPresent") is not True:
        blockers.append("markdown_artifact_missing")
    if evidence.get("sourceRefsPresent") is not True:
        blockers.append("source_refs_missing")
    # Honest external-link status: not_run must not claim networked pass
    if evidence.get("externalLinksStatus") == "not_run" and evidence.get("claimedNetworkPass"):
        blockers.append("external_links_not_run_claimed_pass")
    if evidence.get("naBecauseT0Unused") is True:
        blockers.append("fr09_cannot_na_because_t0_unused")
    return {"ok": len(blockers) == 0, "blockers": blockers, "requirementId": "FR-09"}


def verify_pptx_pages(evidence: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if evidence.get("packagePresent") is not True:
        blockers.append("pptx_package_missing")
    if not evidence.get("pageCount") or int(evidence.get("pageCount") or 0) < 1:
        blockers.append("pptx_no_pages")
    if evidence.get("profileFrozen") is not True:
        blockers.append("pptx_profile_not_frozen")
    if evidence.get("fontEvidence") is not True:
        blockers.append("pptx_font_evidence_missing")
    if evidence.get("fullPageRenderEvidence") is not True:
        blockers.append("pptx_full_page_render_missing")
    # Text extraction / image count must not substitute visual review
    if evidence.get("textExtractionOnlyPass") is True:
        blockers.append("text_extraction_not_visual_pass")
    if evidence.get("visualReviewBound") is not True:
        blockers.append("visual_review_unbound")
    if evidence.get("naBecauseT0Unused") is True:
        blockers.append("fr10_cannot_na_because_t0_unused")
    if evidence.get("markedOptional") is True:
        blockers.append("pptx_cannot_be_optional")
    return {"ok": len(blockers) == 0, "blockers": blockers, "requirementId": "FR-10"}
