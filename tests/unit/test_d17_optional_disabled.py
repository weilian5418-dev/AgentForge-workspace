"""D17-17/18: Deep Agents and delegation remain explicitly disabled."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentforge.builtin.deepagents_bridge import (
    DeepAgentsAdmissionError,
    assert_deep_agents_not_enabled,
    audit_generated_deepagent,
    deep_agents_support_matrix,
    try_import_create_deep_agent,
)
from agentforge.builtin.delegates import (
    DelegationError,
    authorize_delegate,
    delegation_policy,
    reject_spawn_tool,
    stop_descendants,
)
from agentforge.builtin.graph_factory import (
    assert_graph_toolset,
    build_registered_toolset_for_broker,
)
from agentforge.builtin.profiles import default_disabled_profile, validate_builtin_profile
from agentforge.builtin.tools import REGISTERED_TOOL_NAMES


def test_deep_agents_matrix_disabled() -> None:
    matrix = deep_agents_support_matrix()
    assert matrix["enabled"] is False
    assert matrix["status"] == "disabled"
    assert matrix["capabilities"]["taskSubagent"] == "unsupported"
    assert matrix["capabilities"]["filesystemMiddleware"] == "unsupported"


def test_audit_and_backend_refuse() -> None:
    with pytest.raises(DeepAgentsAdmissionError):
        audit_generated_deepagent(object())
    probe = try_import_create_deep_agent()
    assert probe["usable"] is False


def test_profile_rejects_deep_agents_flag() -> None:
    profile = default_disabled_profile()
    dumped = profile.model_dump(by_alias=True)
    dumped["features"]["deepAgents"] = True
    with pytest.raises(DeepAgentsAdmissionError):
        validate_builtin_profile(type(profile).model_validate(dumped))
    with pytest.raises(DeepAgentsAdmissionError):
        assert_deep_agents_not_enabled(type(profile).model_validate(dumped))


def test_delegation_depth_zero() -> None:
    policy = delegation_policy()
    assert policy["enabled"] is False
    assert policy["maxDepth"] == 0
    with pytest.raises(DelegationError) as exc:
        authorize_delegate(parent_depth=0, requested_kind="task")
    assert exc.value.code == "DELEGATION_DISABLED"
    denied = reject_spawn_tool("task")
    assert denied["status"] == "denied"
    kids = stop_descendants(session_id="bsess_x")
    assert kids["registeredCount"] == 0
    assert kids["complete"] is True


def test_toolset_has_no_spawn_tools() -> None:
    tools = build_registered_toolset_for_broker(lambda _n, _a: "ok")
    names = {t.name for t in tools}
    assert names == set(REGISTERED_TOOL_NAMES)
    assert "task" not in names
    assert "spawn_agent" not in names
    assert_graph_toolset(tools)


def test_sample_profile_json_validates() -> None:
    path = Path(__file__).resolve().parents[1] / "fixtures/builtin/builtin-profile.disabled.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    from agentforge.builtin.profiles import (
        BuiltinExecutorProfile,
        compute_profile_config_hash,
        framework_fingerprint,
    )

    raw["frameworkFingerprint"] = framework_fingerprint()
    raw["configHash"] = compute_profile_config_hash(
        {k: v for k, v in raw.items() if k != "configHash"}
    )
    profile = BuiltinExecutorProfile.model_validate(raw)
    assert profile.enabled is False
    assert profile.features.deep_agents is False
    assert profile.delegation.max_depth == 0
    validate_builtin_profile(profile)
