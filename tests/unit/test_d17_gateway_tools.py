"""D17-03: structured tool request/response through ModelGateway."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import pytest

from agentforge.contracts.providers import (
    ModelAuthorizationGrantCreateRequest,
    ModelCallCreateRequest,
    ProviderCreateRequest,
)
from agentforge.core.config import Settings
from agentforge.models.adapters import NormalizedCompletion, NormalizedUsage
from agentforge.models.gateway import ModelGateway, ModelGatewayError
from agentforge.storage.models import ModelAttemptRow, ModelCallRow, UsageRecordRow


class _MemSession:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}
        self.added: list[Any] = []
        self._by_idem: dict[str, Any] = {}

    def add(self, row: Any) -> None:
        self.added.append(row)
        if getattr(row, "id", None):
            self.store[(type(row), row.id)] = row
        key = getattr(row, "idempotency_key", None)
        if key:
            self._by_idem[key] = row

    def flush(self) -> None:
        now = datetime.now(UTC)
        for row in self.added:
            if hasattr(row, "created_at") and getattr(row, "created_at", None) is None:
                row.created_at = now
            if hasattr(row, "updated_at") and getattr(row, "updated_at", None) is None:
                row.updated_at = now

    def commit(self) -> None:
        self.flush()

    def get(self, model: type, key: str) -> Any | None:
        return self.store.get((model, key))

    def scalar(self, stmt: Any) -> Any | None:
        text = str(stmt).lower()
        if "model_calls" in text and "idempotency" in text:
            # Return stored call when any idempotency query runs after a prior
            # insert — tests set _force_idem_hit explicitly.
            if self._by_idem:
                return getattr(self, "_force_idem_hit", None)
            return None
        return None

    def scalars(self, stmt: Any) -> Any:
        class _Result:
            def __init__(self, rows: list[Any]) -> None:
                self._rows = rows

            def __iter__(self):
                return iter(self._rows)

            def all(self) -> list[Any]:
                return list(self._rows)

        attempts = [r for r in self.added if isinstance(r, ModelAttemptRow)]
        return _Result(attempts)


def _provider_and_grant(gw: ModelGateway) -> tuple[str, str]:
    provider = gw.create_provider(
        ProviderCreateRequest.model_validate(
            {
                "adapterType": "openai_compatible",
                "baseUrl": "http://127.0.0.1:9",
                "modelId": "dummy",
                "authMode": "none",
                "networkPolicy": {
                    "networkClass": "local",
                    "allowRedirects": False,
                    "connectTimeoutSeconds": 1,
                    "totalTimeoutSeconds": 2,
                },
            }
        )
    )
    grant = gw.create_grant(
        ModelAuthorizationGrantCreateRequest.model_validate(
            {
                "providerId": provider.provider_id,
                "purpose": "capability_probe",
                "maxCalls": 5,
                "maxOutputTokens": 32,
            }
        )
    )
    return provider.provider_id, grant.grant_id


def test_tools_persisted_and_not_executed(tmp_path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    session = _MemSession()
    gw = ModelGateway(session, settings)  # type: ignore[arg-type]
    provider_id, grant_id = _provider_and_grant(gw)
    fake = NormalizedCompletion(
        text="",
        finish_reason="tool_calls",
        usage=NormalizedUsage(
            input_tokens=1,
            output_tokens=1,
            total_tokens=2,
            source="provider_reported",
        ),
        provider_request_id="req_tools",
        tool_calls=[
            {
                "id": "tc_list_1",
                "type": "function",
                "function": {"name": "list_paths", "arguments": '{"path":"."}'},
            }
        ],
    )
    with patch("agentforge.models.gateway.get_adapter") as get_adapter:
        get_adapter.return_value.complete.return_value = fake
        call = gw.invoke(
            ModelCallCreateRequest.model_validate(
                {
                    "providerId": provider_id,
                    "grantId": grant_id,
                    "purpose": "capability_probe",
                    "messages": [{"role": "user", "content": "list"}],
                    "idempotencyKey": "idem_tools_ok",
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "list_paths",
                                "description": "list",
                                "parameters": {"type": "object", "properties": {}},
                            },
                        }
                    ],
                }
            )
        )
    assert call.status == "succeeded"
    assert call.result_finish_reason == "tool_calls"
    assert call.result_tool_calls[0].id == "tc_list_1"
    assert call.result_tool_calls[0].function.arguments["path"] == "."
    assert call.structured_result_version == 1
    assert any(isinstance(r, UsageRecordRow) for r in session.added)
    kwargs = get_adapter.return_value.complete.call_args.kwargs
    assert kwargs["tools"][0]["function"]["name"] == "list_paths"
    assert kwargs.get("parallel_tool_calls") is False


def test_idempotency_conflict_when_tools_differ(tmp_path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    session = _MemSession()
    gw = ModelGateway(session, settings)  # type: ignore[arg-type]
    provider_id, grant_id = _provider_and_grant(gw)
    fake = NormalizedCompletion(
        text="ok",
        finish_reason="stop",
        usage=NormalizedUsage(source="unknown"),
        tool_calls=[],
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "list_paths",
                "description": "list",
                "parameters": {},
            },
        }
    ]
    with patch("agentforge.models.gateway.get_adapter") as get_adapter:
        get_adapter.return_value.complete.return_value = fake
        first = gw.invoke(
            ModelCallCreateRequest.model_validate(
                {
                    "providerId": provider_id,
                    "grantId": grant_id,
                    "purpose": "capability_probe",
                    "messages": [{"role": "user", "content": "list"}],
                    "idempotencyKey": "idem_tools_conflict",
                    "tools": tools,
                }
            )
        )
    call_row = next(r for r in session.added if isinstance(r, ModelCallRow))
    assert call_row.request_hash
    session._force_idem_hit = call_row  # noqa: SLF001
    with pytest.raises(ModelGatewayError) as exc:
        gw.invoke(
            ModelCallCreateRequest.model_validate(
                {
                    "providerId": provider_id,
                    "grantId": grant_id,
                    "purpose": "capability_probe",
                    "messages": [{"role": "user", "content": "list"}],
                    "idempotencyKey": "idem_tools_conflict",
                    "tools": [],
                }
            )
        )
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"
    assert first.status == "succeeded"


def test_parallel_tools_rejected(tmp_path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    session = _MemSession()
    gw = ModelGateway(session, settings)  # type: ignore[arg-type]
    provider_id, grant_id = _provider_and_grant(gw)
    with pytest.raises(ModelGatewayError) as exc:
        gw.invoke(
            ModelCallCreateRequest.model_validate(
                {
                    "providerId": provider_id,
                    "grantId": grant_id,
                    "purpose": "capability_probe",
                    "messages": [{"role": "user", "content": "x"}],
                    "idempotencyKey": "idem_par",
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "list_paths",
                                "description": "d",
                                "parameters": {},
                            },
                        }
                    ],
                    "parallelToolCalls": True,
                }
            )
        )
    assert exc.value.code == "PARALLEL_TOOLS_UNSUPPORTED"


def test_bad_tool_call_json_fails_call(tmp_path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    session = _MemSession()
    gw = ModelGateway(session, settings)  # type: ignore[arg-type]
    provider_id, grant_id = _provider_and_grant(gw)
    with patch("agentforge.models.gateway.get_adapter") as get_adapter:
        get_adapter.return_value.complete.return_value = NormalizedCompletion(
            text="",
            finish_reason="tool_calls",
            usage=NormalizedUsage(source="unknown"),
            tool_calls=[
                {
                    "id": "tc1",
                    "type": "function",
                    "function": {"name": "list_paths", "arguments": "{not-json"},
                }
            ],
        )
        call = gw.invoke(
            ModelCallCreateRequest.model_validate(
                {
                    "providerId": provider_id,
                    "grantId": grant_id,
                    "purpose": "capability_probe",
                    "messages": [{"role": "user", "content": "x"}],
                    "idempotencyKey": "idem_bad_json",
                }
            )
        )
    assert call.status == "failed"
    assert call.error_code == "INVALID_TOOL_CALLS"
