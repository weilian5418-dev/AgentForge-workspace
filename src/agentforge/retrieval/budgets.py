"""Deterministic context budget selection (D14-12)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

DEFAULT_PACK_BYTES = 64 * 1024
HARD_PACK_BYTES = 128 * 1024
DEFAULT_ITEM_BYTES = 8 * 1024


Priority = Literal["mandatory", "high", "normal", "low"]


@dataclass(frozen=True)
class ContextItem:
    item_id: str
    slice_ref: str
    content_hash: str
    text: str
    reason: str
    priority: Priority
    byte_size: int | None = None

    def size(self) -> int:
        if self.byte_size is not None:
            return self.byte_size
        return len(self.text.encode("utf-8"))


@dataclass(frozen=True)
class ContextBudget:
    max_pack_bytes: int = DEFAULT_PACK_BYTES
    max_items: int = 64
    reserve_bytes: int = 1024  # protocol / framing reserve
    token_limit: int | None = None
    token_counter_version: str | None = None
    native_context_window: str = "unknown"


@dataclass(frozen=True)
class ContextPolicy:
    strategy_version: str = "context-select-v1"
    allow_optional: bool = True


@dataclass
class ContextSelection:
    selected: list[ContextItem] = field(default_factory=list)
    omitted: list[tuple[ContextItem, str]] = field(default_factory=list)
    status: str = "ready"  # ready | needs_input | partial
    reason_code: str | None = None
    used_bytes: int = 0
    estimated_tokens: int | None = None
    token_estimate_version: str | None = None
    native_context_window: str = "unknown"


def _priority_rank(priority: Priority) -> int:
    return {"mandatory": 0, "high": 1, "normal": 2, "low": 3}[priority]


def select_context_items(
    candidates: list[ContextItem] | tuple[ContextItem, ...],
    policy: ContextPolicy,
    budget: ContextBudget,
) -> ContextSelection:
    """Layered deterministic greedy selection. Never drops mandatory to fit."""
    if budget.max_pack_bytes < 1 or budget.max_pack_bytes > HARD_PACK_BYTES:
        return ContextSelection(status="needs_input", reason_code="budget_invalid")
    if budget.token_limit is not None:
        # Strict token bounds require a model-capable registered counter (F13/R10).
        # Approximation counters (e.g. byte-approx-v1) must not pass this gate.
        from agentforge.retrieval.token_counters import resolve_strict_token_counter

        counter = resolve_strict_token_counter(budget.token_counter_version)
        if counter is None:
            return ContextSelection(
                status="needs_input",
                reason_code="strict_token_bound_without_counter",
                native_context_window=budget.native_context_window,
            )

    available = max(0, budget.max_pack_bytes - budget.reserve_bytes)
    ordered = sorted(
        candidates,
        key=lambda c: (_priority_rank(c.priority), c.slice_ref, c.content_hash, c.item_id),
    )

    # Deduplicate identical (content_hash, text) keeping first (highest priority).
    seen_bodies: set[tuple[str, str]] = set()
    deduped: list[ContextItem] = []
    for item in ordered:
        key = (item.content_hash, item.text)
        if key in seen_bodies:
            continue
        seen_bodies.add(key)
        deduped.append(item)

    mandatory = [i for i in deduped if i.priority == "mandatory"]
    optional = [i for i in deduped if i.priority != "mandatory"]

    selection = ContextSelection(native_context_window=budget.native_context_window)
    used = 0

    for item in mandatory:
        size = item.size()
        if used + size > available or len(selection.selected) >= budget.max_items:
            selection.status = "needs_input"
            selection.reason_code = "mandatory_exceeds_budget"
            selection.omitted.append((item, "mandatory_overflow"))
            # Still record other mandatory as omitted — cannot silently drop facts.
            for rest in mandatory[mandatory.index(item) + 1 :]:
                selection.omitted.append((rest, "mandatory_overflow"))
            selection.used_bytes = used
            return selection
        selection.selected.append(item)
        used += size

    if not policy.allow_optional:
        selection.used_bytes = used
        selection.status = "ready"
        return selection

    for item in optional:
        size = item.size()
        if len(selection.selected) >= budget.max_items:
            selection.omitted.append((item, "item_limit"))
            continue
        if used + size > available:
            # Try local trim of this item only (keep head within remaining).
            remaining = available - used
            if remaining < 64:
                selection.omitted.append((item, "byte_budget"))
                continue
            trimmed_text = item.text.encode("utf-8")[:remaining].decode("utf-8", errors="ignore")
            if not trimmed_text:
                selection.omitted.append((item, "byte_budget"))
                continue
            trimmed = ContextItem(
                item_id=item.item_id,
                slice_ref=item.slice_ref,
                content_hash=item.content_hash,
                text=trimmed_text,
                reason=f"{item.reason}|truncated",
                priority=item.priority,
            )
            selection.selected.append(trimmed)
            used += trimmed.size()
            selection.status = "partial"
            selection.reason_code = selection.reason_code or "optional_truncated"
            continue
        selection.selected.append(item)
        used += size

    selection.used_bytes = used
    if selection.status not in {"needs_input", "partial"}:
        selection.status = "ready"
    if budget.token_counter_version:
        # Honest estimate only when counter version declared; not char/4.
        selection.estimated_tokens = None
        selection.token_estimate_version = budget.token_counter_version
    return selection


def recheck_final_budget(
    selection: ContextSelection,
    budget: ContextBudget,
    *,
    rendered_message: str,
) -> ContextSelection:
    """Final gate after message rendering — byte hard limit only unless counter present."""
    rendered_bytes = len(rendered_message.encode("utf-8"))
    if rendered_bytes > budget.max_pack_bytes:
        return ContextSelection(
            selected=list(selection.selected),
            omitted=list(selection.omitted)
            + [(i, "final_render_overflow") for i in selection.selected],
            status="needs_input",
            reason_code="final_message_exceeds_budget",
            used_bytes=rendered_bytes,
            native_context_window=budget.native_context_window,
        )
    if budget.token_limit is not None:
        from agentforge.retrieval.token_counters import resolve_strict_token_counter

        counter = resolve_strict_token_counter(budget.token_counter_version)
        if counter is None:
            return ContextSelection(
                selected=list(selection.selected),
                omitted=list(selection.omitted),
                status="needs_input",
                reason_code="strict_token_bound_without_counter",
                used_bytes=rendered_bytes,
                native_context_window=budget.native_context_window,
            )
        tokens = counter.count(rendered_message)
        selection.estimated_tokens = tokens
        selection.token_estimate_version = counter.version
        if tokens > budget.token_limit:
            return ContextSelection(
                selected=list(selection.selected),
                omitted=list(selection.omitted),
                status="needs_input",
                reason_code="token_limit_exceeded",
                used_bytes=rendered_bytes,
                estimated_tokens=tokens,
                token_estimate_version=counter.version,
                native_context_window=budget.native_context_window,
            )
    selection.used_bytes = rendered_bytes
    return selection
