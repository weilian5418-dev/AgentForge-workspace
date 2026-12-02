"""Explainable ranking over already-authorized hits only (D14-07)."""

from __future__ import annotations

from dataclasses import dataclass

from agentforge.contracts.retrieval import SearchHit


@dataclass(frozen=True)
class RankedHit:
    hit: SearchHit
    score: int
    explanation: str


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def rank_authorized_hits(
    hits: list[SearchHit],
    *,
    query: str,
    limit: int = 10,
) -> list[SearchHit]:
    """Stable, explainable ordering. Never ranks unauthorized candidates."""
    ranked: list[RankedHit] = []
    q = query
    q_cf = query.casefold()
    for hit in hits:
        path = str(hit.relative_path)
        base = _basename(path)
        score = 0
        reasons: list[str] = []
        if path == q or path.casefold() == q_cf:
            score += 100
            reasons.append("exact_path")
        elif base == q or base.casefold() == q_cf:
            score += 40
            reasons.append("basename")
        preview = hit.preview or ""
        if q and q in preview:
            score += 20
            reasons.append("literal_preview")
        if hit.range.symbol_key and hit.range.symbol_key == q:
            score += 80
            reasons.append("exact_symbol")
        # Tie-break inputs baked into explanation for auditability.
        explanation = "+".join(reasons) if reasons else "literal_match"
        scored = SearchHit(
            slice_ref=hit.slice_ref,
            file_id=hit.file_id,
            relative_path=hit.relative_path,
            content_hash=hit.content_hash,
            range=hit.range,
            preview=hit.preview,
            preview_hash=hit.preview_hash,
            score_explanation=explanation,
        )
        ranked.append(RankedHit(hit=scored, score=score, explanation=explanation))

    ranked.sort(
        key=lambda r: (
            -r.score,
            str(r.hit.relative_path),
            r.hit.range.start,
            r.hit.content_hash,
            r.hit.slice_ref,
        )
    )
    return [r.hit for r in ranked[: max(1, min(limit, 50))]]
