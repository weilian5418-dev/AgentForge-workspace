"""Registered token counters (F13/R10). Approximations cannot satisfy strict gates."""

from __future__ import annotations

from typing import Protocol


class TokenCounter(Protocol):
    version: str
    strict_capable: bool

    def count(self, text: str) -> int: ...


class _ByteApproxCounter:
    """Estimate only: ceil(utf8_bytes / 2). Not a model tokenizer — not strict-capable."""

    version = "byte-approx-v1"
    strict_capable = False

    def count(self, text: str) -> int:
        return (len(text.encode("utf-8")) + 1) // 2


_REGISTRY: dict[str, TokenCounter] = {
    _ByteApproxCounter.version: _ByteApproxCounter(),
}


def resolve_token_counter(version: str | None) -> TokenCounter | None:
    if not version:
        return None
    return _REGISTRY.get(version)


def resolve_strict_token_counter(version: str | None) -> TokenCounter | None:
    """Strict token_limit may only use counters marked strict_capable (R10)."""
    counter = resolve_token_counter(version)
    if counter is None or not getattr(counter, "strict_capable", False):
        return None
    return counter


def register_token_counter(counter: TokenCounter) -> None:
    _REGISTRY[counter.version] = counter
