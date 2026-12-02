"""Minimal authenticated control-side bridge for builtin model calls (D17-05).

Workers must not hold provider keys or app DML. This client is intended for
in-process control service use (or a future authenticated RPC). It never
accepts base_url/api_key overrides from model kwargs.
"""

from __future__ import annotations

from typing import Any, Protocol

from agentforge.contracts.providers import ModelCall, ModelCallCreateRequest, ModelToolDef
from agentforge.models.gateway import ModelGateway, ModelGatewayError


class GatewayClientError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GatewayInvoker(Protocol):
    def invoke(self, request: ModelCallCreateRequest) -> ModelCall: ...


class GatewayClient:
    """Thin wrapper that only forwards typed ModelCallCreateRequest objects."""

    def __init__(self, gateway: GatewayInvoker) -> None:
        self._gateway = gateway

    def complete(
        self,
        *,
        provider_id: str,
        grant_id: str,
        purpose: str,
        messages: list[dict[str, Any]],
        idempotency_key: str,
        max_output_tokens: int | None = None,
        input_ids: list[str] | None = None,
        baseline_ids: list[str] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        parallel_tool_calls: bool = False,
    ) -> ModelCall:
        tool_models: list[ModelToolDef] = []
        for tool in tools or []:
            tool_models.append(ModelToolDef.model_validate(tool))
        request = ModelCallCreateRequest.model_validate(
            {
                "providerId": provider_id,
                "grantId": grant_id,
                "purpose": purpose,
                "messages": messages,
                "idempotencyKey": idempotency_key,
                "maxOutputTokens": max_output_tokens,
                "inputIds": input_ids or [],
                "baselineIds": baseline_ids or [],
                "stream": False,
                "tools": [t.model_dump(mode="json", by_alias=True) for t in tool_models],
                "toolChoice": tool_choice,
                "parallelToolCalls": parallel_tool_calls,
            }
        )
        try:
            return self._gateway.invoke(request)
        except ModelGatewayError as exc:
            raise GatewayClientError(exc.code, exc.message) from exc


def gateway_client_from_session(gateway: ModelGateway) -> GatewayClient:
    return GatewayClient(gateway)
