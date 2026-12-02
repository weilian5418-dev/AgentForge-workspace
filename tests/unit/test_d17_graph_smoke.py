"""Smoke: create_agent accepts GatewayChatModel and registered BrokerTools."""

from __future__ import annotations

from unittest.mock import MagicMock

from langchain_core.messages import HumanMessage

from agentforge.builtin.gateway_client import GatewayClient
from agentforge.builtin.graph_factory import build_executor_graph, resolve_runtime_context
from agentforge.builtin.model_bridge import GatewayChatModel
from agentforge.contracts.providers import ModelCall


def test_create_agent_smoke_final_answer() -> None:
    call = ModelCall.model_validate(
        {
            "callId": "m1",
            "providerId": "p",
            "providerConfigVersion": 1,
            "grantId": "g",
            "grantVersion": 1,
            "purpose": "builtin_executor",
            "status": "succeeded",
            "settlementStatus": "none",
            "requestHash": "a" * 64,
            "idempotencyKey": "idem",
            "resultText": "done",
            "resultFinishReason": "stop",
            "resultToolCalls": [],
            "attempts": [],
            "createdAt": "2026-11-14T00:00:00Z",
            "updatedAt": "2026-11-14T00:00:00Z",
        }
    )
    gw = MagicMock()
    gw.invoke.return_value = call
    client = GatewayClient(gw)
    model = GatewayChatModel(client, provider_id="p", grant_id="g", step_idempotency_prefix="step1")
    graph = build_executor_graph(
        model=model,
        broker_invoke=lambda _n, _a: '{"status":"denied","detail":"unused"}',
        checkpointer=None,
    )
    ctx = resolve_runtime_context(session_id="s1", session_ref="r1")
    out = graph.invoke({**ctx, "messages": [HumanMessage(content="say hi")]})
    assert "messages" in out
    assert gw.invoke.called
