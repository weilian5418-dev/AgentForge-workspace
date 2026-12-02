"""Fixed middleware whitelist for builtin executor graph (D17-09)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphInterrupt

from agentforge.builtin.limits import ExecutionLimits, LimitCounters


class BuiltinBoundMiddleware(AgentMiddleware):
    """Enforce session binding, serial tools, and limit counters.

    wrap_tool_call must only invoke the broker — never raw tool handlers with
    side effects outside authorization. GraphInterrupt must propagate.
    """

    def __init__(
        self,
        *,
        broker_invoke: Callable[[str, dict[str, Any]], str],
        limits: ExecutionLimits | None = None,
        counters: LimitCounters | None = None,
        authorized_tool_names: set[str] | None = None,
    ) -> None:
        super().__init__()
        self.broker_invoke = broker_invoke
        self.limits = limits or ExecutionLimits()
        self.counters = counters or LimitCounters()
        self.authorized_tool_names = authorized_tool_names or set()

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        _ = runtime
        breached = self.counters.check(self.limits)
        if breached:
            raise RuntimeError(f"execution_limit:{breached}")
        status = state.get("executor_status") if isinstance(state, dict) else None
        if status in {"quiescing", "stopped", "closed"}:
            raise RuntimeError(f"session_not_runnable:{status}")
        return None

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        _ = runtime
        self.counters.model_calls += 1
        messages = state.get("messages") or [] if isinstance(state, dict) else []
        if messages:
            last = messages[-1]
            tool_calls = getattr(last, "tool_calls", None) or []
            if len(tool_calls) > self.limits.max_concurrent_tools:
                raise RuntimeError("parallel_tools_rejected")
        return {"model_calls": self.counters.model_calls}

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        # Never call the original handler for side effects — broker is authoritative.
        _ = handler
        tool_call = getattr(request, "tool_call", None) or {}
        name = (
            tool_call.get("name")
            if isinstance(tool_call, dict)
            else getattr(tool_call, "name", None)
        )
        args = (
            tool_call.get("args") if isinstance(tool_call, dict) else getattr(tool_call, "args", {})
        )
        call_id = (
            tool_call.get("id") if isinstance(tool_call, dict) else getattr(tool_call, "id", None)
        )
        if not name:
            raise ValueError("tool call missing name")
        if self.authorized_tool_names and name not in self.authorized_tool_names:
            raise ValueError(f"tool {name} not in authorized toolset")
        self.counters.tool_steps += 1
        breached = self.counters.check(self.limits)
        if breached:
            raise RuntimeError(f"execution_limit:{breached}")
        payload = dict(args or {})
        if call_id:
            payload["_tool_call_id"] = call_id
        try:
            result = self.broker_invoke(name, payload)
        except GraphInterrupt:
            raise
        except Exception as exc:
            # Do not swallow GraphInterrupt subclasses; other errors become tool results.
            if isinstance(exc, GraphInterrupt):
                raise
            sig = f"{name}:{type(exc).__name__}"
            self.counters.repeated_failures[sig] = self.counters.repeated_failures.get(sig, 0) + 1
            result = f'{{"status":"failed","detail":"{type(exc).__name__}:{exc}"}}'
        return ToolMessage(content=str(result), tool_call_id=str(call_id or name))
