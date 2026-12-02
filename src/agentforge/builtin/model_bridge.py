"""GatewayChatModel — LangChain BaseChatModel backed by ModelGateway (D17-05)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import BaseTool
from pydantic import ConfigDict, Field, PrivateAttr

from agentforge.builtin.gateway_client import GatewayClient, GatewayClientError

_FORBIDDEN_KWARGS = frozenset(
    {
        "base_url",
        "api_key",
        "openai_api_key",
        "apiKey",
        "provider",
        "model",
        "model_id",
        "endpoint",
        "client",
        "http_client",
    }
)


class GatewayChatModel(BaseChatModel):
    """Chat model that only talks through a trusted GatewayClient.

    Does not create provider SDK clients. Streaming is explicitly unsupported.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    provider_id: str
    grant_id: str
    purpose: str = "builtin_executor"
    max_output_tokens: int | None = None
    input_ids: list[str] = Field(default_factory=list)
    baseline_ids: list[str] = Field(default_factory=list)
    bound_tools: list[dict[str, Any]] = Field(default_factory=list)
    tool_choice: str | dict[str, Any] | None = None
    parallel_tool_calls: bool = False
    # Stable step id prefix for idempotency; caller should set per logical step.
    step_idempotency_prefix: str | None = None
    authorized_tool_names: set[str] = Field(default_factory=set)

    _gateway_client: GatewayClient = PrivateAttr()
    _toolset_fingerprint: str | None = PrivateAttr(default=None)

    def __init__(self, gateway_client: GatewayClient, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._gateway_client = gateway_client

    @property
    def _llm_type(self) -> str:
        return "agentforge_gateway"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        _ = run_manager
        if stop:
            raise ValueError("GatewayChatModel does not support stop sequences via kwargs")
        bad = _FORBIDDEN_KWARGS.intersection(kwargs)
        if bad:
            raise ValueError(f"GatewayChatModel rejects provider override kwargs: {sorted(bad)}")
        if kwargs.get("stream"):
            raise ValueError("GatewayChatModel does not support streaming")

        gateway_messages = to_gateway_messages(messages)
        tools = list(self.bound_tools)
        if tools and self.authorized_tool_names:
            for tool in tools:
                name = str((tool.get("function") or {}).get("name") or "")
                if name not in self.authorized_tool_names:
                    raise ValueError(f"tool {name} is not in the authorized toolset snapshot")

        idem = self.step_idempotency_prefix or f"builtin_model_{uuid.uuid4().hex}"
        try:
            call = self._gateway_client.complete(
                provider_id=self.provider_id,
                grant_id=self.grant_id,
                purpose=self.purpose,
                messages=gateway_messages,
                idempotency_key=idem,
                max_output_tokens=self.max_output_tokens,
                input_ids=list(self.input_ids),
                baseline_ids=list(self.baseline_ids),
                tools=tools or None,
                tool_choice=self.tool_choice,
                parallel_tool_calls=self.parallel_tool_calls,
            )
        except GatewayClientError as exc:
            raise RuntimeError(f"gateway_error:{exc.code}:{exc.message}") from exc

        if call.status != "succeeded":
            raise RuntimeError(f"model_call_{call.status}:{call.error_code or 'unknown'}")

        ai = to_ai_message(call)
        return ChatResult(generations=[ChatGeneration(message=ai)])

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> GatewayChatModel:
        if kwargs:
            raise ValueError(
                f"GatewayChatModel.bind_tools rejects unknown kwargs: {sorted(kwargs)}"
            )
        serialized: list[dict[str, Any]] = []
        names: set[str] = set()
        for tool in tools:
            item = _serialize_tool(tool)
            name = str((item.get("function") or {}).get("name") or "")
            if not name:
                raise ValueError("bound tool missing function.name")
            if self.authorized_tool_names and name not in self.authorized_tool_names:
                raise ValueError(f"tool {name} is not in the authorized toolset snapshot")
            names.add(name)
            serialized.append(item)
        # Return a new view — do not mutate the shared instance.
        clone = self.model_copy(deep=True)
        clone.bound_tools = serialized
        clone.tool_choice = tool_choice
        clone.authorized_tool_names = set(self.authorized_tool_names) or names
        clone._gateway_client = self._gateway_client
        return clone

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Any:
        _ = (messages, stop, run_manager, kwargs)
        raise NotImplementedError("GatewayChatModel streaming is not supported in this release")

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        _ = (messages, stop, run_manager, kwargs)
        raise NotImplementedError("GatewayChatModel async streaming is not supported")
        # Keep async-generator shape for BaseChatModel override compatibility.
        if False:  # pragma: no cover
            yield ChatGenerationChunk(message=AIMessage(content=""))

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        _ = (messages, stop, run_manager, kwargs)
        raise NotImplementedError(
            "GatewayChatModel async generate is not supported; use sync control scheduling"
        )


def to_gateway_messages(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            out.append({"role": "system", "content": _content_to_text(msg.content)})
        elif isinstance(msg, HumanMessage):
            out.append({"role": "user", "content": _content_to_text(msg.content)})
        elif isinstance(msg, AIMessage):
            item: dict[str, Any] = {
                "role": "assistant",
                "content": _content_to_text(msg.content),
            }
            if msg.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": tc.get("id"),
                        "type": "function",
                        "function": {
                            "name": tc.get("name"),
                            "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                        },
                    }
                    for tc in msg.tool_calls
                ]
            out.append(item)
        elif isinstance(msg, ToolMessage):
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id,
                    "content": _content_to_text(msg.content),
                }
            )
        else:
            raise ValueError(f"unsupported message type: {type(msg).__name__}")
    return out


def to_ai_message(call: Any) -> AIMessage:
    tool_calls = []
    for tc in getattr(call, "result_tool_calls", None) or []:
        fn = tc.function
        args = fn.arguments if isinstance(fn.arguments, dict) else {}
        if isinstance(fn.arguments, str) and fn.arguments.strip():
            args = json.loads(fn.arguments)
        tool_calls.append(
            {
                "id": tc.id,
                "name": fn.name,
                "args": args,
                "type": "tool_call",
            }
        )
    return AIMessage(
        content=call.result_text or "",
        tool_calls=tool_calls,
        response_metadata={
            "finish_reason": call.result_finish_reason,
            "model_call_id": call.call_id,
            "provider_request_id": next(
                (a.provider_request_id for a in call.attempts if a.provider_request_id),
                None,
            ),
        },
    )


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _serialize_tool(tool: dict[str, Any] | type | Any | BaseTool) -> dict[str, Any]:
    if isinstance(tool, dict):
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            return tool
        name = str(tool.get("name") or "")
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": str(tool.get("description") or name),
                "parameters": tool.get("parameters") or tool.get("inputSchema") or {},
            },
        }
    if isinstance(tool, BaseTool):
        schema = getattr(tool, "args_schema", None)
        parameters: dict[str, Any]
        if schema is not None and hasattr(schema, "model_json_schema"):
            parameters = schema.model_json_schema()
        else:
            parameters = {"type": "object", "properties": {}}
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": parameters,
            },
        }
    raise ValueError(f"unsupported tool type for GatewayChatModel: {type(tool)!r}")
