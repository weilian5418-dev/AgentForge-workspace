"""Process supervisor: owned-scope stop, identity, unknown without evidence."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from agentforge.adapters.process_supervisor import (
    ExecutionSpec,
    ProcessSupervisor,
    ProcessSupervisorError,
)


def _sleep_argv(seconds: float) -> list[str]:
    return [
        sys.executable,
        "-c",
        (f"import time,sys;\ntime.sleep({seconds})\nsys.stdout.write('done')\n"),
    ]


def test_start_inspect_stop_collect(tmp_path: Path) -> None:
    supervisor = ProcessSupervisor(tmp_path / "executions")
    record = supervisor.start(
        ExecutionSpec(
            operation_id="op_1",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=_sleep_argv(2.0),
            session_ref="s1",
            instance_id="inst_1",
            attempt_id="att_1",
            generation=1,
        )
    )
    alive = supervisor.inspect(record.execution_id)
    assert alive.running is True
    # Job inventory probe is currently None → do not invent childrenRunning=false.
    if alive.supervisor_kind != "job_object" or alive.children_running is None:
        assert alive.writes_quiesced is not True

    stopped = supervisor.request_stop(record.execution_id)
    assert stopped.running is False
    # After a full Job/process-group stop, quiescence is only True when inventory says empty.
    if stopped.supervisor_kind == "job_object" and stopped.children_running is False:
        assert stopped.writes_quiesced is True
    else:
        assert stopped.writes_quiesced is not True or stopped.children_running is False
    result = supervisor.collect_result(record.execution_id)
    assert result["executionId"] == record.execution_id
    assert result["exitCode"] is not None


def test_run_to_completion_persists_execution_ref(tmp_path: Path) -> None:
    supervisor = ProcessSupervisor(tmp_path / "executions")
    collected = supervisor.run_to_completion(
        ExecutionSpec(
            operation_id="op_rtc",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=_sleep_argv(0.2),
            session_ref="s_rtc",
            timeout_sec=5.0,
        )
    )
    assert collected["executionId"].startswith("pex_")
    assert collected["timedOut"] is False
    facts = supervisor.inspect(collected["executionId"])
    assert facts.running is False
    if facts.supervisor_kind == "job_object" and facts.children_running is False:
        assert facts.writes_quiesced is True


def test_get_process_supervisor_is_singleton(tmp_path: Path) -> None:
    from agentforge.adapters.process_supervisor import (
        get_process_supervisor,
        reset_process_supervisors_for_tests,
    )

    reset_process_supervisors_for_tests()
    a = get_process_supervisor(tmp_path / "executions")
    b = get_process_supervisor(tmp_path / "executions")
    assert a is b


def test_wait_drains_large_stdout_without_false_timeout(tmp_path: Path) -> None:
    """Pipe buffers must be drained while waiting or a 256KiB writer stalls."""
    from agentforge.adapters.process_supervisor import (
        get_process_supervisor,
        reset_process_supervisors_for_tests,
    )

    reset_process_supervisors_for_tests()
    supervisor = get_process_supervisor(tmp_path / "executions")
    argv = [
        sys.executable,
        "-c",
        (
            "import sys\n"
            "sys.stdout.write('x' * (256 * 1024))\n"
            "sys.stdout.flush()\n"
        ),
    ]
    record = supervisor.start(
        ExecutionSpec(
            operation_id="op_pipe",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=argv,
            timeout_sec=10.0,
            max_capture_bytes=64_000,
        )
    )
    collected = supervisor.wait_for_exit(record.execution_id, timeout_sec=10.0)
    assert collected["timedOut"] is False
    assert collected["exitCode"] == 0
    assert len(collected["stdout"]) == 64_000
    assert collected.get("stdoutTruncated") is True
    # Same singleton still holds live handles for inspect after wait.
    other = get_process_supervisor(tmp_path / "executions")
    facts = other.inspect(record.execution_id)
    assert facts.running is False
    assert record.supervisor_pid is not None


def test_foreign_process_stop_reports_owner_elsewhere(tmp_path: Path) -> None:
    from unittest.mock import patch

    from agentforge.adapters.process_supervisor import (
        ProcessSupervisor,
        ProcessSupervisorError,
        get_process_supervisor,
        reset_process_supervisors_for_tests,
    )

    reset_process_supervisors_for_tests()
    owner = get_process_supervisor(tmp_path / "executions")
    record = owner.start(
        ExecutionSpec(
            operation_id="op_foreign",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=_sleep_argv(3.0),
        )
    )
    # Durable record claims a different supervisor OS pid that is still alive.
    loaded = owner._load(record.execution_id)
    assert loaded is not None
    loaded.supervisor_pid = (record.supervisor_pid or 0) + 10_000_019
    owner._save(loaded)
    stranger = ProcessSupervisor(tmp_path / "executions")
    with patch(
        "agentforge.adapters.process_supervisor._supervisor_pid_alive",
        return_value=True,
    ):
        facts = stranger.inspect(record.execution_id)
        assert facts.detail == "owned_by_other_supervisor_process"
        assert facts.writes_quiesced is None
        with pytest.raises(ProcessSupervisorError) as exc:
            stranger.request_stop(record.execution_id)
        assert exc.value.code == "owner_elsewhere"
    owner.request_stop(record.execution_id)


def test_claude_rejects_truncated_protocol_stdout(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    from agentforge.adapters import claude_code_agent as cc_mod
    from agentforge.adapters.claude_code_agent import ClaudeCodeAgentAdapter

    monkeypatch.setenv("AGENTFORGE_STATE_DIR", str(tmp_path))
    cc_mod._SESSIONS.clear()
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
    session_ref = created["sessionRef"]
    fake_sup = SimpleNamespace(
        start=lambda spec: SimpleNamespace(execution_id="pex_trunc"),
        wait_for_exit=lambda execution_ref, timeout_sec=None, max_bytes=64000: {
            "executionId": "pex_trunc",
            "exitCode": 0,
            "stdout": '{"type":"result","is_error":true,"result":"partial',
            "stderr": "",
            "timedOut": False,
            "stdoutTruncated": True,
        },
    )
    with patch.object(cc_mod, "_supervisor", return_value=fake_sup):
        out = adapter.submit_task(session_ref=session_ref, payload={"text": "x"})
    assert out["status"] == "failed"
    assert "protocol_stdout_truncated" in out["detail"]


def test_stop_does_not_kill_unrelated_process(tmp_path: Path) -> None:
    import subprocess

    unrelated = subprocess.Popen(  # noqa: S603
        _sleep_argv(5.0),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        supervisor = ProcessSupervisor(tmp_path / "executions")
        record = supervisor.start(
            ExecutionSpec(
                operation_id="op_2",
                workspace_id="ws_1",
                workspace_root=tmp_path,
                argv=_sleep_argv(5.0),
            )
        )
        supervisor.request_stop(record.execution_id)
        assert unrelated.poll() is None
    finally:
        unrelated.kill()
        unrelated.wait(timeout=5)


def test_reconcile_without_handle_keeps_unknown_or_dead(tmp_path: Path) -> None:
    supervisor = ProcessSupervisor(tmp_path / "executions")
    record = supervisor.start(
        ExecutionSpec(
            operation_id="op_3",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=_sleep_argv(0.1),
        )
    )
    # Wait for natural exit then drop live handle via reconcile.
    deadline = time.time() + 5
    while time.time() < deadline:
        facts = supervisor.inspect(record.execution_id)
        if facts.running is False:
            break
        time.sleep(0.05)
    facts = supervisor.reconcile(record.execution_id)
    # After exit, either false+identity ok, or unknown if probe weak — never invent True.
    assert facts.running is not True


def test_identity_mismatch_refuses_stop(tmp_path: Path) -> None:
    supervisor = ProcessSupervisor(tmp_path / "executions")
    record = supervisor.start(
        ExecutionSpec(
            operation_id="op_4",
            workspace_id="ws_1",
            workspace_root=tmp_path,
            argv=_sleep_argv(3.0),
        )
    )
    # Corrupt durable PID to simulate reuse / binding change.
    loaded = supervisor._load(record.execution_id)
    assert loaded is not None
    loaded.pid = loaded.pid + 10_000_000
    supervisor._save(loaded)
    # Keep live handle so inspect sees mismatch between handle.pid and record.pid
    live = supervisor._live[record.execution_id]
    with pytest.raises(ProcessSupervisorError) as exc:
        supervisor.request_stop(record.execution_id)
    assert exc.value.code == "identity_mismatch"
    # Clean up real process
    process = live["process"]
    process.kill()
    process.wait(timeout=5)


def test_missing_execution_ref_unknown(tmp_path: Path) -> None:
    supervisor = ProcessSupervisor(tmp_path / "executions")
    facts = supervisor.inspect("pex_missing")
    assert facts.support == "unknown"
    assert facts.running is None
    assert facts.children_running is None
    assert facts.writes_quiesced is None


def test_adapter_inspect_without_supervisor_is_unknown(tmp_path: Path, monkeypatch) -> None:
    from agentforge.adapters.claude_code_agent import _SESSIONS, ClaudeCodeAgentAdapter

    monkeypatch.setenv("AGENTFORGE_STATE_DIR", str(tmp_path))
    _SESSIONS.clear()
    _SESSIONS["s_no_sup"] = {
        "sessionRef": "s_no_sup",
        "workspaceId": "ws",
        "cwd": str(tmp_path),
        "running": False,
    }
    out = ClaudeCodeAgentAdapter().inspect_execution(session_ref="s_no_sup")
    assert out["running"] is False
    assert out["childrenRunning"] is None
    assert out["writesQuiesced"] is None
    assert out["support"] == "unknown"
