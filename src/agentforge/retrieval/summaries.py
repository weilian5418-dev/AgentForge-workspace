"""Extractive summary cards; model summary requires explicit grant (D14-13)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from agentforge.contracts.retrieval import (
    ContextPack,
    CoverageSummary,
    SummaryCard,
)
from agentforge.driver.binding import sha256_hex
from agentforge.retrieval.budgets import ContextItem
from agentforge.retrieval.contexts import ContextPackResult


class SummaryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SummaryGrant:
    """Explicit authorization to egress pack content to a model provider."""

    grant_id: str
    provider_id: str
    purpose: str
    pack_id: str
    max_bytes: int
    budget_reservation_id: str | None = None


def _first_line(text: str, limit: int = 200) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:limit]


def build_extractive_summary(
    pack: ContextPack,
    *,
    selected_texts: list[tuple[str, str, str]],
    # (slice_ref, reason, text)
    uncertain: list[str] | None = None,
    still_needed: list[str] | None = None,
    mandatory_missing: bool = False,
) -> SummaryCard:
    """Deterministic extractive card — never invents source refs."""
    known: list[str] = []
    source_parts: list[str] = []
    for slice_ref, _reason, text in selected_texts:
        snippet = _first_line(text)
        if not snippet:
            continue
        known.append(f"{snippet} [{slice_ref}]")
        source_parts.append(f"{slice_ref}:{hashlib.sha256(text.encode()).hexdigest()}")
        if len(known) >= 32:
            break

    if mandatory_missing:
        return SummaryCard(
            summary_id=f"sum_{uuid4().hex}",
            pack_id=pack.pack_id,
            strategy="extractive_v1",
            strategy_version="1",
            summary_hash=sha256_hex({"status": "blocked", "pack": pack.pack_hash}),
            source_digest=sha256_hex({"sources": source_parts}),
            known=known,
            uncertain=list(uncertain or []),
            still_needed=list(still_needed or pack.missing_reads)[:32],
            coverage=CoverageSummary(
                quality="partial",
                reason_code="mandatory_missing",
                evidence_status="not_verified",
            ),
            status="failed",
        )

    # Reject empty fabricated success.
    if not known and not (still_needed or pack.missing_reads):
        raise SummaryError("empty_summary", "extractive summary has no sourced facts")

    body = {
        "packId": pack.pack_id,
        "packHash": pack.pack_hash,
        "known": known,
        "uncertain": list(uncertain or []),
        "stillNeeded": list(still_needed or pack.missing_reads)[:32],
    }
    return SummaryCard(
        summary_id=f"sum_{uuid4().hex}",
        pack_id=pack.pack_id,
        strategy="extractive_v1",
        strategy_version="1",
        summary_hash=sha256_hex(body),
        source_digest=sha256_hex({"sources": source_parts, "packHash": pack.pack_hash}),
        known=known,
        uncertain=list(uncertain or [])[:32],
        still_needed=list(still_needed or pack.missing_reads)[:32],
        coverage=CoverageSummary(
            quality="complete" if not pack.missing_reads else "partial",
            evidence_status="not_verified",
        ),
        status="ready",
    )


def build_extractive_from_pack_result(
    result: ContextPackResult,
    *,
    uncertain: list[str] | None = None,
) -> SummaryCard:
    if result.pack is None:
        raise SummaryError("pack_unavailable", result.reason_code or "no pack")
    texts = [(item.slice_ref, item.reason, item.text) for item in result.selection.selected]
    return build_extractive_summary(
        result.pack,
        selected_texts=texts,
        uncertain=uncertain,
        still_needed=[f"{i.slice_ref}:{r}" for i, r in result.selection.omitted],
        mandatory_missing=result.status == "needs_input",
    )


def validate_summary_sources(
    card: SummaryCard,
    *,
    allowed_slice_refs: set[str],
) -> None:
    """Ensure every claimed known fact cites an allowed slice — no invented refs."""
    for fact in card.known:
        if "[" not in fact or not fact.endswith("]"):
            raise SummaryError("unsourced_fact", "known fact missing slice citation")
        ref = fact[fact.rfind("[") + 1 : -1]
        if ref not in allowed_slice_refs:
            raise SummaryError("invented_source_ref", f"unknown slice citation: {ref}")


def request_model_summary(
    pack: ContextPack,
    *,
    grant: SummaryGrant | None,
    provider_client: Any | None = None,
) -> SummaryCard:
    """Model summary only with explicit grant; otherwise refuse without calling provider."""
    if grant is None:
        raise SummaryError("summary_grant_required", "model summary requires egress grant")
    if grant.pack_id != pack.pack_id:
        raise SummaryError("grant_pack_mismatch", "grant is not bound to this pack")
    if grant.purpose not in {"context_summary", "handoff_summary"}:
        raise SummaryError("grant_purpose_invalid", f"unsupported purpose={grant.purpose}")
    if provider_client is None:
        raise SummaryError(
            "provider_unavailable",
            "grant present but provider client not configured; not inventing summary",
        )
    # Deliberately do not auto-invoke: callers must use Gateway with budget reservation.
    raise SummaryError(
        "model_summary_not_dispatched",
        "use ModelGateway with pack allowlist; this helper only validates grant preconditions",
    )


def summary_from_items(
    pack: ContextPack,
    items: list[ContextItem],
) -> SummaryCard:
    return build_extractive_summary(
        pack,
        selected_texts=[(i.slice_ref, i.reason, i.text) for i in items],
    )
