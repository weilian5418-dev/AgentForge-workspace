"""Retained WorkBuddy + DeepSeek Harness adapter honesty (T0 primary is Claude+DSH)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from agentforge.adapters.deepseek_harness_agent import (
    DeepseekHarnessAgentAdapter,
    resolve_dsh_cli,
)
from agentforge.adapters.workbuddy_agent import WorkbuddyAgentAdapter
from agentforge.discovery.service import AgentDiscoveryService


def test_discovery_service_includes_new_adapters(tmp_path: Path) -> None:
    wb = tmp_path / "WorkBuddy.exe"
    wb.write_bytes(b"mz")
    dsh_exe = tmp_path / "DeepSeek Harness.exe"
    dsh_exe.write_bytes(b"mz")
    dsh_cli = tmp_path / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    dsh_cli.parent.mkdir(parents=True)
    dsh_cli.write_text("@echo off\n", encoding="utf-8")

    with (
        patch(
            "agentforge.adapters.workbuddy_agent._candidate_desktop_exes",
            return_value=[wb],
        ),
        patch(
            "agentforge.adapters.workbuddy_agent._editor_sdk_supervisor",
            return_value=None,
        ),
        patch("agentforge.adapters.workbuddy_agent.shutil.which", return_value=None),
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
        patch(
            "agentforge.adapters.workbuddy_agent.uninstall_display_entries",
            return_value=[],
        ),
    ):
        found = AgentDiscoveryService().discover(
            environments=["windows_native"],
            adapter_ids=["workbuddy_agent", "deepseek_harness_agent"],
        )
    products = {row.product_id for row in found}
    assert products == {"workbuddy", "deepseek_harness"}
    assert all(row.auth_status == "unknown" for row in found)


def test_resolve_dsh_cli_from_install_tree(tmp_path: Path) -> None:
    exe = tmp_path / "DeepSeek Harness.exe"
    exe.write_bytes(b"mz")
    cli = tmp_path / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    cli.parent.mkdir(parents=True)
    cli.write_text("@echo off\n", encoding="utf-8")
    assert resolve_dsh_cli(exe) == cli


def test_workbuddy_wsl_not_faked() -> None:
    assert WorkbuddyAgentAdapter().discover("wsl") == []
    assert DeepseekHarnessAgentAdapter().discover("wsl") == []


def test_workbuddy_create_session_via_wbipc(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from agentforge.adapters import workbuddy_agent as wb_mod

    ws = tmp_path / "ws"
    ws.mkdir()
    fake_client = SimpleNamespace(
        session=SimpleNamespace(
            connection_epoch="ce-unit",
            pipes=["wb.request", "wb.entitlement"],
            protocol=1,
        ),
        list_pipes=lambda: ["wb.request", "wb.entitlement"],
        get_pipe=lambda pipe: {
            "wb.request": {"channel": "c:wb.request", "methods": ["http.fetch"]},
            "wb.entitlement": {
                "channel": "c:wb.entitlement",
                "methods": ["subscription.check"],
            },
        }[pipe],
        close=lambda: None,
    )
    with patch.object(wb_mod, "connect_default", return_value=fake_client):
        result = WorkbuddyAgentAdapter().create_session(
            profile_id="p",
            workspace_id="ws_1",
            operation_id="op_1",
            context={"workspaceRoot": str(ws)},
        )
    assert result["status"] == "succeeded"
    assert result["sessionRef"] == "ce-unit"
    assert result["workspaceId"] == "ws_1"
    assert result["cwd"] == str(ws.resolve())
    assert result["pipeMap"]["wb.request"]["methods"] == ["http.fetch"]
    assert "ticket" not in json.dumps(result).lower()
    submit = WorkbuddyAgentAdapter().submit_task(session_ref="ce-unit", payload={"text": "hi"})
    assert submit["status"] == "unsupported"


def test_dsh_probe_authentication_env_only(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with patch(
        "agentforge.adapters.deepseek_harness_agent._shared_dsh_home",
        return_value=tmp_path / "no-shared",
    ):
        absent = DeepseekHarnessAgentAdapter().probe_authentication(installation_ref=str(tmp_path))
    assert absent["status"] == "unauthenticated"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-logged")
    present = DeepseekHarnessAgentAdapter().probe_authentication(installation_ref=str(tmp_path))
    assert present["status"] == "authenticated"
    assert "env:DEEPSEEK_API_KEY_present" in present["evidenceRefs"]
    assert "test-key-not-logged" not in str(present)


def test_create_profile_uses_dsh_auth_probe(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from agentforge.discovery.registry import create_profile

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-logged")
    exe = tmp_path / "DeepSeek Harness.exe"
    exe.write_bytes(b"mz")
    session = MagicMock()
    installation = SimpleNamespace(
        id="inst_1",
        location_ref=str(exe),
        product_version="0.2.1-rc.3",
        environment_id="windows_native",
        product_id="deepseek_harness",
    )
    session.get.return_value = installation
    session.add = MagicMock()
    session.flush = MagicMock()
    with (
        patch(
            "agentforge.discovery.registry.get_adapter",
            return_value=DeepseekHarnessAgentAdapter(),
        ),
        patch.object(
            DeepseekHarnessAgentAdapter,
            "inspect",
            return_value={"status": "supported", "detail": "path_exists"},
        ),
    ):
        profile, check = create_profile(
            session, installation_id="inst_1", adapter_id="deepseek_harness_agent"
        )
    assert profile.auth_status == "authenticated"
    assert any(str(x).startswith("auth:authenticated") for x in check.evidence_refs)
    assert "test-key-not-logged" not in str(check.evidence_refs)


def test_dsh_submit_and_stop_after_create(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from agentforge.adapters import deepseek_harness_agent as dsh_mod
    from agentforge.adapters.dsh_runtime import HeadlessRunResult

    dsh = tmp_path / "dsh.cmd"
    dsh.write_text("@echo off\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    isolated = tmp_path / "iso"
    adapter = DeepseekHarnessAgentAdapter()
    with (
        patch.object(dsh_mod, "resolve_dsh_cli", return_value=dsh),
        patch.object(dsh_mod, "bootstrap_headless_profile"),
        patch.object(
            dsh_mod,
            "run_headless",
            return_value=HeadlessRunResult(
                exit_code=0,
                session_id="session-abc",
                events=[{"type": "session", "sessionId": "session-abc"}],
            ),
        ),
    ):
        created = adapter.create_session(
            profile_id="p",
            workspace_id="ws_1",
            operation_id="op_1",
            context={"dshHome": str(isolated), "workspaceRoot": str(ws)},
        )
    assert created["status"] == "succeeded"
    stdout = (
        '{"type":"session","sessionId":"session-abc"}\n'
        '{"type":"final","text":"done"}\n'
    )
    fake_sup = SimpleNamespace(
        start=lambda spec: SimpleNamespace(execution_id="pex_dsh_1"),
        wait_for_exit=lambda execution_ref, timeout_sec=None, max_bytes=64000: {
            "executionId": "pex_dsh_1",
            "exitCode": 0,
            "stdout": stdout,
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
    with patch.object(dsh_mod, "_supervisor", return_value=fake_sup):
        submitted = adapter.submit_task(session_ref="session-abc", payload={"text": "say hi"})
    assert submitted["status"] == "succeeded"
    assert submitted["finalText"] == "done"
    assert dsh_mod._SESSIONS["session-abc"]["executionRef"] == "pex_dsh_1"
    with patch.object(dsh_mod, "_supervisor", return_value=fake_sup):
        inspection = adapter.inspect_execution(session_ref="session-abc")
    assert inspection["running"] is False
    assert inspection["writesQuiesced"] is True
    assert inspection["childrenRunning"] is False
    assert inspection.get("support") == "supported"
    assert inspection["workspaceId"] == "ws_1"
    with patch.object(dsh_mod, "_supervisor", return_value=fake_sup):
        stop = adapter.request_stop(session_ref="session-abc", operation_id="op_stop")
    assert stop["status"] == "succeeded"
    assert adapter.close_session(session_ref="session-abc")["status"] == "succeeded"
