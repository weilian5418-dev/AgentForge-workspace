"""Builtin execution limits (D17-09/15)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ExecutionLimits:
    max_model_calls: int = 20
    max_tool_steps: int = 40
    max_concurrent_tools: int = 1
    max_execution_seconds: int = 1800
    max_wait_seconds: int = 86_400
    max_repeated_failure: int = 3
    max_messages: int = 64


@dataclass
class LimitCounters:
    model_calls: int = 0
    tool_steps: int = 0
    repeated_failures: dict[str, int] = field(default_factory=dict)

    def check(self, limits: ExecutionLimits) -> str | None:
        if self.model_calls > limits.max_model_calls:
            return "max_model_calls"
        if self.tool_steps > limits.max_tool_steps:
            return "max_tool_steps"
        for signature, count in self.repeated_failures.items():
            if count > limits.max_repeated_failure:
                return f"max_repeated_failure:{signature}"
        return None


def check_execution_limits(counters: LimitCounters, limits: ExecutionLimits) -> str | None:
    return counters.check(limits)


def detect_repeated_failure(counters: LimitCounters, signature: str) -> int:
    counters.repeated_failures[signature] = counters.repeated_failures.get(signature, 0) + 1
    return counters.repeated_failures[signature]


def reserve_step_budget(
    *,
    counters: LimitCounters,
    limits: ExecutionLimits,
    kind: str,
) -> None:
    """Increment durable counters before side effects; raises if exhausted."""
    if kind == "model":
        counters.model_calls += 1
    elif kind == "tool":
        counters.tool_steps += 1
    hit = counters.check(limits)
    if hit:
        raise RuntimeError(f"execution_limit:{hit}")
