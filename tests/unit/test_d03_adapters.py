"""D03 adapter honesty: unsupported/unknown are normal; no fake auto."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from agentforge.adapters.builtin_agent import BuiltinAgentAdapter
from agentforge.adapters.claude_code_agent import ClaudeCodeAgentAdapter
from agentforge.adapters.cli_agent import CliCodingAgentAdapter
from agentforge.adapters.cursor_agent import CursorAgentAdapter
from agentforge.adapters.deepseek_harness_agent import DeepseekHarnessAgentAdapter
from agentforge.adapters.registry import get_adapter, list_adapter_ids
from agentforge.adapters.workbuddy_agent import WorkbuddyAgentAdapter
from agentforge.core.config import Settings


def test_registry_lists_candidates() -> None:
    ids = list_adapter_ids()
    assert ids == [
        "builtin_agent",
        "claude_code_agent",
        "cli_coding_agent",
        "cursor_agent",
        "deepseek_harness_agent",
        "workbuddy_agent",
    ]
    assert get_adapter("cursor_agent").adapter_id == "cursor_agent"
    assert get_adapter("cli_coding_agent").adapter_id == "cli_coding_agent"
    assert get_adapter("claude_code_agent").adapter_id == "claude_code_agent"
    assert get_adapter("workbuddy_agent").adapter_id == "workbuddy_agent"
    assert get_adapter("deepseek_harness_agent").adapter_id == "deepseek_harness_agent"
    assert isinstance(get_adapter("claude_code_agent"), ClaudeCodeAgentAdapter)
    builtin = get_adapter("builtin_agent")
    assert isinstance(builtin, BuiltinAgentAdapter)
    assert builtin.adapter_id == "builtin_agent"
    # Registered ≠ enabled/schedulable: default feature flag keeps it off.
    disabled = BuiltinAgentAdapter(Settings(builtin_executor_enabled=False))
    inspect = disabled.inspect("platform:builtin")
    assert inspect["featureEnabled"] is False
    assert inspect["schedulable"] is False
    assert disabled.submit_task(session_ref="x", payload={})["status"] == "unsupported"


def test_cursor_matrix_is_manual_assisted_in_d03() -> None:
    matrix = CursorAgentAdapter().validate_capabilities("pending")
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
    assert matrix.capabilities["createSession"] == "unknown"
    assert matrix.access_level() == "manual_assisted"
    assert matrix.limits.get("nativeApproval") == (
        "platform_ledger_ready_product_roundtrip_unevidenced"
    )


def test_cli_matrix_events_unsupported() -> None:
    matrix = CliCodingAgentAdapter().validate_capabilities("pending")
    assert matrix.capabilities["events"] == "unsupported"
    assert matrix.access_level() == "manual_assisted"
    assert matrix.limits.get("wslDiscovery") == "unsupported"
    assert (
        CliCodingAgentAdapter().respond_approval(
            session_ref="s", native_request_id="n", decision="allow"
        )["status"]
        == "unsupported"
    )


def test_wsl_discovery_not_faked_from_host_path(tmp_path: Path, monkeypatch) -> None:
    fake = tmp_path / "codex.exe"
    fake.write_bytes(b"mz")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert CliCodingAgentAdapter().discover("wsl") == []
    assert CursorAgentAdapter().discover("wsl") == []
    assert ClaudeCodeAgentAdapter().discover("wsl") == []
    native = CliCodingAgentAdapter().discover("windows_native")
    assert all(item["productId"] != "cli_coding_agent" for item in native)
    assert all(item["productId"] in {"claude", "codex", "aider"} for item in native)
    assert all("adapterType:cli_coding_agent" in item["notes"] for item in native)


def test_create_session_not_faked() -> None:
    with patch(
        "agentforge.adapters.workbuddy_agent.connect_default",
        side_effect=RuntimeError("should not connect without workspace"),
    ):
        for adapter in (
            CursorAgentAdapter(),
            CliCodingAgentAdapter(),
            ClaudeCodeAgentAdapter(),
            WorkbuddyAgentAdapter(),
            DeepseekHarnessAgentAdapter(),
        ):
            result = adapter.create_session(
                profile_id="aprof_x", workspace_id="ws_x", operation_id="op_x", context={}
            )
            assert result["status"] in {"unknown", "unsupported", "failed"}


def test_workbuddy_matrix_without_wbipc_is_manual() -> None:
    with patch(
        "agentforge.adapters.workbuddy_agent.probe_wbipc_available",
        return_value={"available": False, "ticketPresent": False},
    ):
        matrix = WorkbuddyAgentAdapter().validate_capabilities("pending")
        submit = WorkbuddyAgentAdapter().submit_task(session_ref="s", payload={"text": "x"})
    assert matrix.access_level() == "manual_assisted"
    assert matrix.capabilities["createSession"] == "unknown"
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
    assert submit["status"] == "unknown"


def test_workbuddy_matrix_with_wbipc_is_limited_auto() -> None:
    with patch(
        "agentforge.adapters.workbuddy_agent.probe_wbipc_available",
        return_value={"available": True, "ticketPresent": True},
    ):
        matrix = WorkbuddyAgentAdapter().validate_capabilities("pending")
    assert matrix.access_level() == "limited_auto"
    assert matrix.capabilities["createSession"] == "supported"
    assert matrix.capabilities["submitTask"] == "unsupported"
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"


def test_dsh_matrix_limited_auto_without_approval() -> None:
    matrix = DeepseekHarnessAgentAdapter().validate_capabilities("pending")
    assert matrix.access_level() == "limited_auto"
    assert matrix.capabilities["createSession"] == "supported"
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
    assert (
        DeepseekHarnessAgentAdapter().submit_task(session_ref="missing", payload={"text": "x"})[
            "status"
        ]
        == "unknown"
    )


def test_workbuddy_discover_desktop_exe(tmp_path: Path) -> None:
    exe = tmp_path / "WorkBuddy.exe"
    exe.write_bytes(b"mz")
    with (
        patch(
            "agentforge.adapters.workbuddy_agent._candidate_desktop_exes",
            return_value=[exe],
        ),
        patch(
            "agentforge.adapters.workbuddy_agent._editor_sdk_supervisor",
            return_value=None,
        ),
        patch("agentforge.adapters.workbuddy_agent.shutil.which", return_value=None),
        patch(
            "agentforge.adapters.workbuddy_agent.uninstall_display_entries",
            return_value=[],
        ),
        patch(
            "agentforge.adapters.workbuddy_agent.probe_wbipc_available",
            return_value={"available": True, "ticketPresent": True},
        ),
    ):
        found = WorkbuddyAgentAdapter().discover("windows_native")
    assert len(found) == 1
    assert found[0]["productId"] == "workbuddy"
    assert found[0]["authStatus"] == "unknown"
    assert "codebuddy_cli_not_on_path" in found[0]["notes"]
    assert "wbipc_endpoint_present" in found[0]["notes"]


def test_dsh_create_session_refuses_shared_home(tmp_path: Path) -> None:
    from agentforge.adapters import deepseek_harness_agent as dsh_mod
    from agentforge.adapters.dsh_runtime import HeadlessRunResult

    dsh = tmp_path / "dsh.cmd"
    dsh.write_text("@echo off\n", encoding="utf-8")
    shared = tmp_path / ".dsh"
    shared.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    with (
        patch.object(dsh_mod, "resolve_dsh_cli", return_value=dsh),
        patch("agentforge.adapters.dsh_runtime.shared_dsh_home", return_value=shared),
    ):
        refused = DeepseekHarnessAgentAdapter().create_session(
            profile_id="p",
            workspace_id="w",
            operation_id="o",
            context={"dshHome": str(shared), "workspaceRoot": str(ws)},
        )
    assert refused["status"] == "unknown"
    assert "refusing shared" in refused["detail"]

    isolated = tmp_path / "isolated-dsh"
    with (
        patch.object(dsh_mod, "resolve_dsh_cli", return_value=dsh),
        patch.object(dsh_mod, "bootstrap_headless_profile"),
        patch.object(
            dsh_mod,
            "run_headless",
            return_value=HeadlessRunResult(
                exit_code=0,
                session_id="session-test-1",
                events=[{"type": "session", "sessionId": "session-test-1"}],
            ),
        ),
    ):
        ok = DeepseekHarnessAgentAdapter().create_session(
            profile_id="p",
            workspace_id="ws_1",
            operation_id="o",
            context={"dshHome": str(isolated), "workspaceRoot": str(ws)},
        )
    assert ok["status"] == "succeeded"
    assert ok["sessionRef"] == "session-test-1"
    assert ok["workspaceId"] == "ws_1"
    assert ok["cwd"] == str(ws.resolve())


def test_passive_discover_uses_which_without_launch(tmp_path: Path) -> None:
    fake = tmp_path / "cursor.exe"
    fake.write_text("x", encoding="utf-8")
    with patch("agentforge.adapters.cursor_agent.shutil.which", return_value=str(fake)):
        with patch("agentforge.adapters.cursor_agent.Path.home", return_value=tmp_path):
            found = CursorAgentAdapter().discover("windows_native")
    assert found
    assert all(
        "no_session_started" in row.get("notes", []) or "no_secret_read" in row.get("notes", [])
        for row in found
    )
    assert all(row["authStatus"] == "unknown" for row in found)
