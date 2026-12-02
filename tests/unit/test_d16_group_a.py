"""D16 Group A: contracts, platform_tool auth, network/creds, names/schemas."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from agentforge.contracts.tools import (
    McpServerConfigCreateRequest,
    validate_support_matrix,
)
from agentforge.permissions.action import action_descriptor_digest
from agentforge.permissions.evaluator import EvaluationRequest, evaluate
from agentforge.permissions.platform_actions import (
    build_tool_action_descriptor,
    consume_platform_once,
    decide_platform_action,
    evaluate_platform_tool_action,
    resolve_tool_subject,
)
from agentforge.storage.models import ApprovalMappingRow, PlatformActionAuthorizationRow
from agentforge.tooling.auth import apply_auth_for_resource, resolve_auth_profile
from agentforge.tooling.authorization import (
    build_tool_input_manifest,
    hash_arguments,
    input_manifest_hash,
    prepare_action_descriptor,
)
from agentforge.tooling.contracts import (
    CredentialRef,
    McpCallScope,
    RegisteredEndpoint,
    ToolActionParams,
)
from agentforge.tooling.credentials import InMemoryMcpCredentialStore, credential_audit_stamp
from agentforge.tooling.names import (
    ToolNameError,
    compute_definition_hash,
    detect_name_collisions,
    reject_or_disambiguate,
    validate_original_name,
)
from agentforge.tooling.network import McpNetworkError, validate_registered_endpoint
from agentforge.tooling.schemas import SchemaBoundError, validate_arguments, validate_tool_schema


def test_support_matrix_rejects_bad_transport_and_command() -> None:
    with pytest.raises(ValueError, match="Unsupported transport"):
        validate_support_matrix(transport="sse", protocols=["2025-11-25"])
    with pytest.raises(ValueError, match="command"):
        validate_support_matrix(
            transport="stdio",
            protocols=["2025-11-25"],
            command=["/bin/evil"],
        )
    with pytest.raises(ValueError, match="headers"):
        validate_support_matrix(
            transport="streamable_http",
            protocols=["2025-11-25"],
            headers={"Authorization": "x"},
        )
    with pytest.raises(ValueError, match="platform_tool"):
        validate_support_matrix(
            transport="streamable_http",
            protocols=["2025-11-25"],
            approval_authority="native_adapter",
        )


def test_server_config_rejects_authority_and_wrong_shape() -> None:
    with pytest.raises(ValidationError):
        McpServerConfigCreateRequest.model_validate(
            {
                "displayName": "demo",
                "transport": "streamable_http",
                "endpoint": {
                    "url": "https://example.com/mcp",
                    "networkPolicyRef": "np_1",
                },
                "approvalAuthority": "platform_tool",
            }
        )
    with pytest.raises(ValidationError):
        McpServerConfigCreateRequest.model_validate(
            {
                "displayName": "demo",
                "transport": "streamable_http",
                "stdio": {"executionProfileRef": "ep_1", "profileVersion": 1},
            }
        )


def test_tool_name_collision_and_definition_hash() -> None:
    assert validate_original_name("read_file") == "read_file"
    with pytest.raises(ToolNameError):
        validate_original_name("../evil")
    assert detect_name_collisions(["a", "b", "a"]) == ["a"]
    with pytest.raises(ToolNameError, match="Duplicate"):
        reject_or_disambiguate(["x", "x"])
    h1 = compute_definition_hash(
        original_name="echo",
        input_schema={"type": "object", "properties": {"msg": {"type": "string"}}},
        output_schema=None,
    )
    h2 = compute_definition_hash(
        original_name="echo",
        input_schema={"type": "object", "properties": {"msg": {"type": "number"}}},
        output_schema=None,
    )
    assert h1 != h2
    assert len(h1) == 64


def test_schema_rejects_external_ref_and_validates_args() -> None:
    with pytest.raises(SchemaBoundError, match="not allowed"):
        validate_tool_schema({"$ref": "https://evil.example/schema.json"})
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    }
    validate_tool_schema(schema)
    validate_arguments({"path": "src/a.py"}, schema)
    with pytest.raises(SchemaBoundError):
        validate_arguments({"path": "src/a.py", "extra": 1}, schema)


def test_network_rejects_metadata_and_remote_http() -> None:
    with pytest.raises(McpNetworkError, match="blocked|not allowed"):
        validate_registered_endpoint(
            RegisteredEndpoint(
                url="http://169.254.169.254/latest/meta-data",
                transport="streamable_http",
                network_policy_ref="np_1",
                allow_loopback=False,
            ),
            network_class="remote",
            resolve_dns=False,
        )
    with pytest.raises(McpNetworkError, match="HTTPS"):
        validate_registered_endpoint(
            RegisteredEndpoint(
                url="http://example.com/mcp",
                transport="streamable_http",
                network_policy_ref="np_1",
            ),
            network_class="remote",
            resolve_dns=False,
        )
    validate_registered_endpoint(
        RegisteredEndpoint(
            url="https://example.com/mcp",
            transport="streamable_http",
            network_policy_ref="np_1",
        ),
        network_class="remote",
        resolve_dns=False,
    )


def test_credentials_isolated_and_oauth_unsupported() -> None:
    store = InMemoryMcpCredentialStore()
    assert store.production_safe is False
    ref = store.put(
        secret="tok_secret", auth_profile="static_bearer", audience="https://api.example"
    )
    meta, secret = (
        store.describe(ref.credential_ref, version=1),
        store.resolve(ref.credential_ref, version=1),
    )
    assert secret == "tok_secret"
    stamp = credential_audit_stamp(credential_ref=ref.credential_ref, version=1)
    assert "tok_secret" not in str(stamp)
    assert resolve_auth_profile(
        wants_oauth=True, has_static_credential=False, local_unauthenticated=False
    ) == ("oauth_unsupported")
    assert (
        apply_auth_for_resource(None, resource_audience=None, auth_profile="oauth_unsupported")
        == "unsupported"
    )
    assert (
        apply_auth_for_resource(
            CredentialRef(
                credential_ref=ref.credential_ref,
                version=1,
                auth_profile="static_bearer",
                audience="https://api.example",
            ),
            resource_audience="https://api.example",
            auth_profile="static_bearer",
        )
        == "allow"
    )
    from agentforge.tooling.auth import McpAuthError

    with pytest.raises(McpAuthError, match="audience"):
        apply_auth_for_resource(
            CredentialRef(
                credential_ref=ref.credential_ref,
                version=1,
                auth_profile="static_bearer",
                audience="https://other",
            ),
            resource_audience="https://api.example",
            auth_profile="static_bearer",
        )
    assert meta.status == "active"


def _tool_params(**overrides: Any) -> ToolActionParams:
    base = {
        "server_id": "mcpsrv_1",
        "config_version": 1,
        "catalog_hash": "a" * 64,
        "tool_binding_id": "mcpbind_1",
        "original_name": "echo",
        "definition_hash": "b" * 64,
        "arguments_hash": "c" * 64,
        "input_manifest_hash": "d" * 64,
        "effect_class": "read",
        "grant_version": 1,
        "network_policy_hash": "e" * 64,
        "protocol_version": "2025-11-25",
        "max_result_bytes": 1024,
        "price_policy_hash": "f" * 64,
    }
    base.update(overrides)
    return ToolActionParams(**base)


def _platform_auth(
    digest: str,
    scope: str,
    *,
    status: str = "approved",
    user_decision: str | None = "approve",
    attempt_id: str | None = "att_1",
) -> PlatformActionAuthorizationRow:
    now = datetime.now(UTC)
    return PlatformActionAuthorizationRow(
        id="platauth_1",
        authority="platform_tool",
        requester_principal="user_1",
        decided_by="user_1",
        context_kind="run",
        run_id="run_1",
        role_id=None,
        instance_id=None,
        attempt_id=attempt_id,
        session_ref="sess_1",
        workspace_id="ws_1",
        action_digest=digest,
        scope=scope,
        action_json={},
        grant_version=1,
        status=status,
        user_decision=user_decision,
        expires_at=now + timedelta(hours=1),
        decided_at=now,
        created_at=now,
        updated_at=now,
    )


def test_platform_tool_digest_drift_and_once_consume() -> None:
    subject = resolve_tool_subject(
        principal="user_1",
        workspace_id="ws_1",
        workspace_root="/tmp/ws",
        run_id="run_1",
        attempt_id="att_1",
        generation=1,
        session_ref="sess_1",
    )
    params = _tool_params()
    scope = McpCallScope(
        server_id="mcpsrv_1",
        config_version=1,
        catalog_hash="a" * 64,
        tool_binding_id="mcpbind_1",
        definition_hash="b" * 64,
        effect_class="read",
        resource_fingerprint="1" * 64,
        network_policy_hash="e" * 64,
    )
    descriptor, digest = prepare_action_descriptor(subject=subject, params=params, call_scope=scope)
    auth = _platform_auth(digest, descriptor.scope)
    assert evaluate_platform_tool_action(descriptor=descriptor, authorization=auth).permitted

    # Argument change → digest drift
    params2 = _tool_params(arguments_hash="9" * 64)
    desc2 = build_tool_action_descriptor(subject=subject, params=params2, scope=descriptor.scope)
    drifted = evaluate_platform_tool_action(descriptor=desc2, authorization=auth)
    assert drifted.verdict == "deny"
    assert drifted.code == "action_digest_mismatch"

    assert consume_platform_once(auth, operation_id="mcpop_1") is True
    assert auth.status == "consumed"
    assert consume_platform_once(auth, operation_id="mcpop_2") is False
    assert auth.consumed_by_operation_id == "mcpop_1"


def test_platform_reject_and_decide() -> None:
    subject = resolve_tool_subject(
        principal="user_1",
        workspace_id="ws_1",
        workspace_root="/tmp/ws",
        run_id="run_1",
        attempt_id="att_1",
        generation=1,
    )
    params = _tool_params()
    scope = McpCallScope(
        server_id="mcpsrv_1",
        config_version=1,
        catalog_hash="a" * 64,
        tool_binding_id="mcpbind_1",
        definition_hash="b" * 64,
        effect_class="read",
        resource_fingerprint="1" * 64,
        network_policy_hash="e" * 64,
    ).as_scope_string()
    descriptor = build_tool_action_descriptor(subject=subject, params=params, scope=scope)
    digest = action_descriptor_digest(descriptor)
    pending = _platform_auth(digest, scope, status="pending", user_decision=None)
    decide_platform_action(
        pending,
        decision="reject",
        expected_action_digest=digest,
        decided_by="user_1",
    )
    result = evaluate_platform_tool_action(descriptor=descriptor, authorization=pending)
    assert result.verdict == "deny"
    assert result.code == "user_rejected"


def test_native_adapter_still_requires_native_confirmed() -> None:
    """D04 regression: platform_tool must not weaken native_confirmed gate."""
    now = datetime.now(UTC)
    from agentforge.permissions.action import ActionDescriptor

    desc = ActionDescriptor(
        operation_type="runner:write_file",
        params={"path": "a.py"},
        workspace_id="ws_1",
        workspace_root="/tmp/ws",
        scope="file:write:src/",
        attempt_id="att_1",
        generation=1,
        session_ref="sess_1",
    ).normalized()
    appr = ApprovalMappingRow(
        id="appr_1",
        run_id=None,
        instance_id=None,
        role_id=None,
        stage_id=None,
        attempt_id="att_1",
        action_digest=action_descriptor_digest(desc),
        action="write_file",
        native_request_id="n1",
        status="confirmed",
        user_decision="approve",
        native_confirmed=False,
        mapping_json={"platformScope": "file:write:src/", "sessionRef": "sess_1"},
        expires_at=now + timedelta(hours=1),
        created_at=now,
        updated_at=now,
    )
    result = evaluate(EvaluationRequest(descriptor=desc, mode="execute", approval=appr))
    assert result.verdict == "deny"
    assert result.code == "native_unconfirmed"


def test_input_manifest_hash_stable() -> None:
    m1 = build_tool_input_manifest(arguments={"b": 2, "a": 1})
    m2 = build_tool_input_manifest(arguments={"a": 1, "b": 2})
    assert m1.arguments_hash == m2.arguments_hash == hash_arguments({"a": 1, "b": 2})
    assert input_manifest_hash(m1) == input_manifest_hash(m2)
