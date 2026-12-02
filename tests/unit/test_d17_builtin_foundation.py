"""D17-01..05 foundation tests — feature-off, profiles, tools, context, bridge."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agentforge.adapters.builtin_agent import BuiltinAgentAdapter
from agentforge.adapters.registry import get_adapter, list_adapter_ids
from agentforge.builtin.context import (
    BuiltinContextError,
    build_actual_context_manifest,
    resolve_builtin_context,
    revalidate_context_for_egress,
)
from agentforge.builtin.gateway_client import GatewayClient
from agentforge.builtin.model_bridge import GatewayChatModel, to_ai_message, to_gateway_messages
from agentforge.builtin.profiles import (
    BUILTIN_ADAPTER_ID,
    BUILTIN_PRODUCT_ID,
    build_builtin_capability_matrix,
    default_disabled_profile,
    is_builtin_enabled,
    is_platform_builtin_product,
    validate_builtin_profile,
)
from agentforge.contracts.providers import ModelCall
from agentforge.core.config import Settings


def test_feature_defaults_off() -> None:
    assert Settings().builtin_executor_enabled is False
    assert is_builtin_enabled(Settings()) is False


def test_expected_revision_is_current_head() -> None:
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_builtin_adapter_registered() -> None:
    assert BUILTIN_ADAPTER_ID in list_adapter_ids()
    adapter = get_adapter(BUILTIN_ADAPTER_ID)
    assert isinstance(adapter, BuiltinAgentAdapter)


def test_discover_does_not_require_feature() -> None:
    adapter = BuiltinAgentAdapter(Settings(builtin_executor_enabled=False))
    found = adapter.discover("platform")
    assert found[0]["productId"] == BUILTIN_PRODUCT_ID
    assert "no_model_call" in found[0]["notes"]


def test_create_session_feature_off_is_unsupported() -> None:
    adapter = BuiltinAgentAdapter(Settings(builtin_executor_enabled=False))
    result = adapter.create_session(
        profile_id="p1",
        workspace_id="w1",
        operation_id="op1",
        context={},
    )
    assert result["status"] == "unsupported"


def test_capability_matrix_feature_off() -> None:
    matrix = build_builtin_capability_matrix(settings=Settings(builtin_executor_enabled=False))
    assert matrix.capabilities["createSession"] == "unsupported"
    assert matrix.capabilities["delegation"] == "unsupported"
    assert matrix.limits["countsTowardExternalT0"] is False


def test_platform_builtin_product_helper() -> None:
    assert is_platform_builtin_product(BUILTIN_PRODUCT_ID)
    assert not is_platform_builtin_product("claude_code")


def test_validate_profile_rejects_deep_agents() -> None:
    profile = default_disabled_profile()
    dumped = profile.model_dump(by_alias=True)
    dumped["features"]["deepAgents"] = True
    from agentforge.builtin.deepagents_bridge import DeepAgentsAdmissionError

    with pytest.raises(DeepAgentsAdmissionError):
        validate_builtin_profile(
            type(profile).model_validate(dumped),
            settings=Settings(builtin_executor_enabled=True),
        )


def test_normalize_tool_calls_rejects_duplicates() -> None:
    from agentforge.models.adapters import AdapterError, normalize_model_completion_tool_calls

    with pytest.raises(AdapterError):
        normalize_model_completion_tool_calls(
            [
                {"id": "1", "function": {"name": "a", "arguments": "{}"}},
                {"id": "1", "function": {"name": "b", "arguments": "{}"}},
            ]
        )


def test_normalize_tool_calls_parses_arguments() -> None:
    from agentforge.models.adapters import normalize_model_completion_tool_calls

    out = normalize_model_completion_tool_calls(
        [{"id": "tc1", "function": {"name": "propose_write", "arguments": '{"path":"a.md"}'}}]
    )
    assert out[0]["function"]["arguments"]["path"] == "a.md"


def test_context_rejects_stale_snippet_hash() -> None:
    bad_hash = "0" * 64
    with pytest.raises(BuiltinContextError) as exc:
        resolve_builtin_context(
            file_snippets=[{"content": "hello", "contentHash": bad_hash, "path": "a.md"}]
        )
    assert exc.value.code == "STALE_FRAGMENT_HASH"


def test_context_egress_rejects_unauthorized_message() -> None:
    frags = resolve_builtin_context(user_goal="authorized goal")
    manifest = build_actual_context_manifest(
        grant_id="g1",
        provider_id="p1",
        provider_config_version=1,
        fragments=frags,
    )
    with pytest.raises(BuiltinContextError) as exc:
        revalidate_context_for_egress(
            manifest=manifest,
            messages=[{"role": "user", "content": "other goal"}],
        )
    assert exc.value.code == "UNAUTHORIZED_EGRESS"


def test_gateway_chat_model_rejects_api_key_kwargs() -> None:
    client = GatewayClient(MagicMock())
    model = GatewayChatModel(
        client,
        provider_id="prov_1",
        grant_id="grant_1",
    )
    with pytest.raises(ValueError, match="rejects provider override"):
        model._generate([HumanMessage(content="hi")], api_key="secret")  # noqa: SLF001


def test_to_gateway_and_ai_message_roundtrip_shapes() -> None:
    msgs = [
        SystemMessage(content="policy"),
        HumanMessage(content="goal"),
        AIMessage(
            content="",
            tool_calls=[
                {"id": "tc1", "name": "list_paths", "args": {"path": "."}, "type": "tool_call"}
            ],
        ),
    ]
    gateway_msgs = to_gateway_messages(msgs)
    assert gateway_msgs[0]["role"] == "system"
    assert gateway_msgs[2]["tool_calls"][0]["id"] == "tc1"

    call = ModelCall.model_validate(
        {
            "callId": "mcall_1",
            "providerId": "p1",
            "providerConfigVersion": 1,
            "grantId": "g1",
            "grantVersion": 1,
            "purpose": "builtin_executor",
            "status": "succeeded",
            "settlementStatus": "none",
            "requestHash": "a" * 64,
            "idempotencyKey": "idem_1",
            "resultText": "",
            "resultFinishReason": "tool_calls",
            "resultToolCalls": [
                {
                    "id": "tc1",
                    "type": "function",
                    "function": {"name": "list_paths", "arguments": {"path": "."}},
                }
            ],
            "structuredResultVersion": 1,
            "attempts": [],
            "createdAt": "2026-11-14T00:00:00Z",
            "updatedAt": "2026-11-14T00:00:00Z",
        }
    )
    ai = to_ai_message(call)
    assert ai.tool_calls[0]["id"] == "tc1"
    assert ai.tool_calls[0]["name"] == "list_paths"


def test_gateway_client_forwards_tools() -> None:
    gateway = MagicMock()
    gateway.invoke.return_value = SimpleNamespace(status="succeeded", result_text="ok")
    client = GatewayClient(gateway)
    client.complete(
        provider_id="p1",
        grant_id="g1",
        purpose="builtin_executor",
        messages=[{"role": "user", "content": "hi"}],
        idempotency_key="idem_x",
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "list_paths",
                    "description": "list",
                    "parameters": {"type": "object"},
                },
            }
        ],
    )
    req = gateway.invoke.call_args.args[0]
    assert req.tools[0].function.name == "list_paths"
