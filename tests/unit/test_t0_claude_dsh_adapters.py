"""T0 product adapters: Claude Code CLI + DeepSeek Harness honesty."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentforge.adapters.claude_code_agent import ClaudeCodeAgentAdapter
from agentforge.adapters.claude_code_runtime import resolve_claude_cli
from agentforge.adapters.deepseek_harness_agent import DeepseekHarnessAgentAdapter
from agentforge.discovery.service import AgentDiscoveryService


def test_discovery_service_includes_claude_and_dsh(tmp_path: Path) -> None:
    claude = tmp_path / "claude.cmd"
    claude.write_text("@echo off\n", encoding="utf-8")
    dsh_exe = tmp_path / "DeepSeek Harness.exe"
    dsh_exe.write_bytes(b"mz")
    dsh_cli = tmp_path / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    dsh_cli.parent.mkdir(parents=True)
    dsh_cli.write_text("@echo off\n", encoding="utf-8")

    with (
        patch(
            "agentforge.adapters.claude_code_agent.resolve_claude_cli",
            return_value=claude,
        ),
        patch(
            "agentforge.adapters.claude_code_agent.probe_version",
            return_value={"ok": True, "versionText": "2.1.0 (Claude Code)", "detail": "version_ok"},
        ),
        patch(
            "agentforge.adapters.deepseek_harness_agent._candidate_desktop_exes",
            return_value=[dsh_exe],
        ),
        patch(
            "agentforge.adapters.deepseek_harness_agent.shutil.which",
            return_value=None,
        ),
        patch(
            "agentforge.adapters.deepseek_harness_agent.uninstall_display_entries",
            return_value=[],
        ),
    ):
        found = AgentDiscoveryService().discover(
            environments=["windows_native"],
            adapter_ids=["claude_code_agent", "deepseek_harness_agent"],
        )
    products = {row.product_id for row in found}
    assert products == {"claude_code", "deepseek_harness"}
    assert all(row.auth_status == "unknown" for row in found)


def test_resolve_claude_cli_prefers_env(tmp_path: Path, monkeypatch) -> None:
    bin_path = tmp_path / "claude.exe"
    bin_path.write_bytes(b"mz")
    monkeypatch.setenv("AGENTFORGE_CLAUDE_BIN", str(bin_path))
    assert resolve_claude_cli() == bin_path


def test_claude_create_and_submit_mocked(tmp_path: Path) -> None:
    from agentforge.adapters import claude_code_agent as cc_mod

    ws = tmp_path / "ws"
    ws.mkdir()
    claude = tmp_path / "claude.cmd"
    claude.write_text("@echo off\n", encoding="utf-8")
    adapter = ClaudeCodeAgentAdapter()
    with (
        patch.object(cc_mod, "resolve_claude_cli", return_value=claude),
        patch.object(
            cc_mod,
            "probe_version",
            return_value={"ok": True, "versionText": "2.1.0", "detail": "version_ok"},
        ),
    ):
        created = adapter.create_session(
            profile_id="p",
            workspace_id="ws_1",
            operation_id="op_1",
            context={"workspaceRoot": str(ws)},
        )
    assert created["status"] == "succeeded"
    session_ref = created["sessionRef"]
    assert session_ref.startswith("ccsess_")
    fake_sup = SimpleNamespace(
        start=lambda spec: SimpleNamespace(execution_id="pex_claude_1"),
        wait_for_exit=lambda execution_ref, timeout_sec=None, max_bytes=64000: {
            "executionId": "pex_claude_1",
            "exitCode": 0,
            "stdout": json.dumps(
                {"type": "result", "session_id": "native-sess-1", "result": "hello"}
            ),
            "stderr": "",
            "timedOut": False,
        },
        inspect=lambda execution_ref: SimpleNamespace(
            running=False,
            children_running=False,
            writes_quiesced=True,
            support="supported",
            detail="job_empty_after_exit",
        ),
        request_stop=lambda execution_ref: SimpleNamespace(
            running=False,
            children_running=False,
            writes_quiesced=True,
            support="supported",
            detail="job_empty_after_exit",
        ),
    )
    with patch.object(cc_mod, "_supervisor", return_value=fake_sup):
        submitted = adapter.submit_task(session_ref=session_ref, payload={"text": "say hi"})
    assert submitted["status"] == "sent"
    assert submitted["finalText"] == "hello"
    assert submitted["nativeSessionId"] == "native-sess-1"
    assert submitted["receiptRef"] == "native-sess-1"
    dumped = json.dumps(submitted)
    assert "sk-ant" not in dumped
    assert "api_key" not in dumped.casefold()
    meta = cc_mod._SESSIONS[session_ref]
    assert meta["executionRef"] == "pex_claude_1"
    with patch.object(cc_mod, "_supervisor", return_value=fake_sup):
        inspection = adapter.inspect_execution(session_ref=session_ref)
    assert inspection["running"] is False
    assert inspection["writesQuiesced"] is True
    assert inspection["nativeSessionId"] == "native-sess-1"
    assert adapter.close_session(session_ref=session_ref)["status"] == "succeeded"


def test_claude_matrix_limited_auto_without_approval() -> None:
    with patch(
        "agentforge.adapters.claude_code_agent.resolve_claude_cli",
        return_value=Path("C:/fake/claude.cmd"),
    ):
        matrix = ClaudeCodeAgentAdapter().validate_capabilities("pending")
    assert matrix.access_level() == "limited_auto"
    assert matrix.capabilities["createSession"] == "supported"
    assert matrix.capabilities["submitTask"] == "supported"
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
    assert matrix.limits.get("bypassPermissions") is False


def test_claude_probe_auth_env_only(monkeypatch, tmp_path: Path) -> None:
    from agentforge.adapters.claude_code_runtime import probe_auth_status

    claude = tmp_path / "claude.cmd"
    claude.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with patch("agentforge.adapters.claude_code_runtime.subprocess.run") as run:
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"loggedIn": false}\n',
            stderr="",
        )
        absent = probe_auth_status(claude)
    assert absent["status"] == "unauthenticated"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-logged")
    present = probe_auth_status(claude)
    assert present["status"] == "authenticated"
    assert "test-key-not-logged" not in str(present)
    assert "env:ANTHROPIC_API_KEY_present" in present["evidenceRefs"]


def test_claude_rejects_bypass_permissions(tmp_path: Path) -> None:
    from agentforge.adapters import claude_code_agent as cc_mod

    ws = tmp_path / "ws"
    ws.mkdir()
    claude = tmp_path / "claude.cmd"
    claude.write_text("@echo off\n", encoding="utf-8")
    with (
        patch.object(cc_mod, "resolve_claude_cli", return_value=claude),
        patch.object(
            cc_mod,
            "probe_version",
            return_value={"ok": True, "versionText": "2.1.0", "detail": "version_ok"},
        ),
    ):
        created = ClaudeCodeAgentAdapter().create_session(
            profile_id="p",
            workspace_id="ws",
            operation_id="op",
            context={"workspaceRoot": str(ws), "permissionMode": "bypassPermissions"},
        )
    assert created["status"] == "unsupported"


def test_dsh_still_limited_auto() -> None:
    matrix = DeepseekHarnessAgentAdapter().validate_capabilities("pending")
    assert matrix.access_level() == "limited_auto"
    assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
