"""Execution limits, restore boundaries and real ledger queries (no external services)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from agentforge.core.config import Settings
from agentforge.operations import restore
from agentforge.operations.gates import GateError, assert_dispatch_allowed
from agentforge.runner import profiles
from agentforge.runner.profiles import execute_profile
from agentforge.runtime import drain_providers as drains
from agentforge.runtime import managed_worker, supervisor
from agentforge.runtime.health import probe_component_identity
from agentforge.runtime.instance import PlatformInstance, current_process_key, write_runtime_record

IMAGE = "example/check@sha256:" + "a" * 64


@pytest.fixture
def docker(monkeypatch):
    monkeypatch.setattr(profiles, "container_runtime_available", lambda: (True, "test daemon"))
    monkeypatch.setattr(profiles.shutil, "which", lambda _: "docker")


def test_container_validates_before_daemon_probe(tmp_path, monkeypatch):
    probe = Mock(side_effect=AssertionError("invalid input must not probe Docker"))
    monkeypatch.setattr(profiles, "container_runtime_available", probe)
    for image in ("ubuntu:latest", "--privileged@sha256:" + "a" * 64, "test@sha256:abc"):
        result = execute_profile(
            "run_in_container",
            workspace_root=tmp_path,
            params={"image": image, "command": ["check"]},
        )
        assert result["errorCode"] == "image_digest_required"
    probe.assert_not_called()


@pytest.mark.parametrize("command", ["echo ok", [], ["x\x00y"], [1]])
def test_container_rejects_invalid_argv(tmp_path, command):
    result = execute_profile(
        "run_in_container", workspace_root=tmp_path, params={"image": IMAGE, "command": command}
    )
    assert result["errorCode"] == "invalid_command"


def test_container_argv_and_output(tmp_path, monkeypatch, docker):
    launched = []

    def spawn(args, **kwargs):
        launched.append((args, kwargs))
        kwargs["stdout"].write(b"check passed")
        return SimpleNamespace(poll=lambda: 0, returncode=0)

    monkeypatch.setattr(profiles.subprocess, "Popen", spawn)
    monkeypatch.setenv("AGENTFORGE_API_TOKEN", "private-token")
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    result = execute_profile(
        "run_in_container",
        workspace_root=tmp_path,
        params={"image": IMAGE, "command": ["check", "a; & b"]},
    )
    assert result["status"] == "succeeded"
    assert result["stdout"] == "check passed"
    args, kwargs = launched[0]
    assert args[-4:] == ["--entrypoint", "check", IMAGE, "a; & b"]
    assert {"--network=none", "--read-only", "--cap-drop=ALL", "--pull=never"} <= set(args)
    assert "AGENTFORGE_API_TOKEN" not in kwargs["env"]
    assert "OPENAI_API_KEY" not in kwargs["env"]
    assert "shell" not in kwargs
    mount = args[args.index("--mount") + 1]
    assert mount == f"type=bind,source={tmp_path.resolve()},target=/workspace"


@pytest.mark.parametrize("cleanup_ok,expected", [(True, "failed"), (False, "unknown")])
def test_container_timeout_requires_cleanup_proof(
    tmp_path, monkeypatch, docker, cleanup_ok, expected
):
    process = SimpleNamespace(poll=lambda: None, kill=Mock(), wait=Mock())
    monkeypatch.setattr(profiles.subprocess, "Popen", lambda *a, **k: process)
    ticks = iter([0, 2])
    monkeypatch.setattr(
        profiles, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None)
    )
    cleanup = Mock(return_value=cleanup_ok)
    monkeypatch.setattr(profiles, "_remove_container", cleanup)
    result = execute_profile(
        "run_in_container",
        workspace_root=tmp_path,
        params={"image": IMAGE, "command": ["check"], "timeoutSeconds": 1},
    )
    assert result["status"] == expected
    assert result["errorCode"] == "container_timeout"
    assert result["cleanupConfirmed"] is cleanup_ok
    assert cleanup.call_args.args[1].startswith("agentforge-runner-")
    process.kill.assert_called_once()


def test_container_output_budget(tmp_path, monkeypatch, docker):
    def spawn(*args, **kwargs):
        kwargs["stdout"].write(b"x" * 2048)
        kwargs["stdout"].flush()
        return SimpleNamespace(poll=lambda: None, kill=Mock(), wait=Mock())

    monkeypatch.setattr(profiles.subprocess, "Popen", spawn)
    monkeypatch.setattr(profiles, "_remove_container", lambda *a: True)
    result = execute_profile(
        "run_in_container",
        workspace_root=tmp_path,
        params={"image": IMAGE, "command": ["check"], "maxOutputBytes": 1024},
    )
    assert result["errorCode"] == "container_output_limit"
    assert result["status"] == "failed"


def test_daemon_unavailable_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "container_runtime_available", lambda: (False, "daemon offline"))
    result = execute_profile(
        "run_in_container", workspace_root=tmp_path, params={"image": IMAGE, "command": ["check"]}
    )
    assert result["status"] == "blocked"
    assert result["detail"] == "daemon offline"


@pytest.fixture
def restore_case(tmp_path):
    url = "postgresql+psycopg://migrator:secret@127.0.0.1:5432/isolated_restore"
    plan = restore.prepare_restore_plan(
        source_snapshot_id="snapshot_test",
        target_state_dir=tmp_path / "state",
        target_database_url=url,
        authorize_restore=True,
        empty_database_attested=True,
    )
    archive = tmp_path / "backup.dump"
    archive.write_bytes(b"PGDMP" + b"x" * 100)
    return dict(
        plan=plan,
        archive_path=archive,
        unpack_root=tmp_path,
        authorize_restore=True,
        expected_plan_hash=plan.plan_hash,
        target_database_url=url,
    )


def test_restore_defaults_to_plan_only(restore_case, monkeypatch):
    run = Mock(side_effect=AssertionError("must not execute"))
    monkeypatch.setattr(restore.subprocess, "run", run)
    result = restore.restore_database_archive(**restore_case)
    assert result["status"] == "blocked"
    run.assert_not_called()


def test_restore_rejects_target_change_before_launch(restore_case):
    restore_case["target_database_url"] = "postgresql://migrator@localhost/other"
    with pytest.raises(restore.RestoreError, match="differs"):
        restore.restore_database_archive(**restore_case, execute_restore=True)


def test_restore_requires_expected_hash(restore_case):
    restore_case.pop("expected_plan_hash")
    with pytest.raises(restore.RestoreError, match="planHash"):
        restore.restore_database_archive(**restore_case, execute_restore=True)


@pytest.mark.parametrize("result_code,status", [(0, "awaiting_reconciliation"), (1, "failed")])
def test_restore_executes_transaction_without_password_in_argv(
    restore_case, monkeypatch, result_code, status
):
    monkeypatch.setattr(restore.shutil, "which", lambda _: "pg_restore")
    probe = Mock()
    monkeypatch.setattr(restore, "_assert_database_empty", probe)
    run = Mock(return_value=SimpleNamespace(returncode=result_code))
    monkeypatch.setattr(restore.subprocess, "run", run)
    result = restore.restore_database_archive(**restore_case, execute_restore=True)
    assert result["status"] == status
    args = run.call_args.args[0]
    assert "secret" not in repr(args)
    assert run.call_args.kwargs["env"]["PGPASSWORD"] == "secret"
    assert "--single-transaction" in args and "--no-owner" in args
    assert "--clean" not in args
    assert "secret" not in repr(result)
    probe.assert_called_once()
    journal = Path(restore_case["plan"].target_state_dir) / "runtime"
    for file in journal.rglob("*.json*"):
        assert "secret" not in file.read_text(encoding="utf-8")
    with pytest.raises(GateError):
        assert_dispatch_allowed(
            Settings(state_dir=Path(restore_case["plan"].target_state_dir)), intent="new_work"
        )


def test_restore_timeout_stays_gated(restore_case, monkeypatch):
    monkeypatch.setattr(restore.shutil, "which", lambda _: "pg_restore")
    monkeypatch.setattr(restore, "_assert_database_empty", Mock())
    monkeypatch.setattr(
        restore.subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("x", 1))
    )
    result = restore.restore_database_archive(**restore_case, execute_restore=True)
    assert result["status"] == "failed"
    assert result["gateMode"] == "restore"


def test_restore_checks_actual_database_emptiness(restore_case, monkeypatch):
    monkeypatch.setattr(restore.shutil, "which", lambda _: "pg_restore")
    monkeypatch.setattr(
        restore,
        "_assert_database_empty",
        Mock(side_effect=restore.RestoreError("target_not_empty", "Live target not empty")),
    )
    run = Mock()
    monkeypatch.setattr(restore.subprocess, "run", run)
    result = restore.restore_database_archive(**restore_case, execute_restore=True)
    assert result["status"] == "blocked"
    run.assert_not_called()


def test_model_drain_queries_real_rows(tmp_path):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS app"))
        conn.execute(
            text("CREATE TABLE app.model_calls(id TEXT, status TEXT, settlement_status TEXT)")
        )
        conn.execute(text("INSERT INTO app.model_calls VALUES ('settled', 'succeeded', 'settled')"))
        conn.execute(
            text("INSERT INTO app.model_calls VALUES ('unresolved', 'succeeded', 'unresolved')")
        )
        conn.execute(text("INSERT INTO app.model_calls VALUES ('running', 'running', 'none')"))
    with Session(engine) as session:
        report = drains._model_provider(session)
        assert report["verification"] == "pending"
        assert {r["operationId"] for r in report["pending"]} == {"unresolved", "running"}
        session.execute(text("DELETE FROM app.model_calls WHERE id != 'settled'"))
        assert drains._model_provider(session)["verification"] == "verified_empty"
    engine.dispose()


def test_render_drain_keeps_unknown_operations():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS app"))
        conn.execute(text("CREATE TABLE app.document_operations(id TEXT, status TEXT)"))
        conn.execute(
            text(
                "INSERT INTO app.document_operations VALUES ('uncertain', 'unknown'), ('done', 'succeeded')"
            )
        )
    with Session(engine) as session:
        report = drains._render_provider(session)
        assert [r["operationId"] for r in report["pending"]] == ["uncertain"]
    engine.dispose()


def test_drain_missing_table_does_not_skip_later_probes(monkeypatch):
    engine = create_engine("sqlite://")
    called = []

    def broken(session):
        session.execute(text("SELECT * FROM missing_table"))

    def next_probe(session):
        called.append(session.execute(text("SELECT 1")).scalar())
        return {"verification": "verified_empty"}

    monkeypatch.setattr(drains, "DRAIN_PROVIDERS", {"missing": broken, "next": next_probe})
    with Session(engine) as session:
        report = drains.collect_full_drain_report(session)
        assert report["verification"] == "unknown"
        assert report["drainComplete"] is False
    assert called == [1]
    engine.dispose()


def test_api_health_requires_recorded_process_identity(tmp_path):
    settings = Settings(_env_file=None, state_dir=tmp_path / "state")
    assert probe_component_identity("api", mode="dev", settings=settings)["health"] == "not_ready"
    record = PlatformInstance(
        instance_id="test",
        pid=os.getpid(),
        started_at="test",
        host="127.0.0.1",
        port=8765,
        run_mode="dev",
        stage="running",
        version="test",
        components=[],
        process_key=current_process_key(),
    )
    write_runtime_record(settings, record)
    assert probe_component_identity("api", mode="dev", settings=settings)["health"] == "ready"
    record.process_key = "reused-pid"
    write_runtime_record(settings, record)
    assert probe_component_identity("api", mode="dev", settings=settings)["health"] == "not_ready"
    assert (
        probe_component_identity("queue-worker", mode="dev", settings=settings)["health"]
        == "not_ready"
    )


def test_archive_verification_streams(tmp_path):
    from agentforge.operations.backup import verify_database_archive

    archive = tmp_path / "backup.dump"
    data = b"PGDMP" + b"x" * 2000000
    archive.write_bytes(data)
    result = verify_database_archive(archive)
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["ok"] is True


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user@localhost/isolated?dbname=agentforge",
        "postgresql://user@localhost/isolated?host=elsewhere",
        "sqlite:///isolated",
        "postgresql://user@localhost/isolated?options=-csearch_path=app",
    ],
)
def test_restore_rejects_target_override_urls(tmp_path, url):
    with pytest.raises(restore.RestoreError, match="target overrides"):
        restore.prepare_restore_plan(
            source_snapshot_id="snapshot_test", target_state_dir=tmp_path, target_database_url=url
        )


def test_restore_refuses_encoded_business_database(tmp_path):
    plan = restore.prepare_restore_plan(
        source_snapshot_id="snapshot_test",
        target_state_dir=tmp_path,
        target_database_url="postgresql://user@localhost/agent%66orge",
        authorize_restore=True,
        empty_database_attested=True,
    )
    assert plan.status == "blocked"
    assert "business_database_refused:agentforge" in plan.blockers


def _worker_registration(settings, name="queue-worker"):
    registration_id = "a" * 32
    path = managed_worker.registration_path(settings, name, registration_id)
    record = {
        "id": name,
        "registrationId": registration_id,
        "pid": os.getpid(),
        "processKey": current_process_key(),
        "workerId": 42,
        "state": "running",
    }
    managed_worker.write_registration(path, record)
    return path, record


def test_worker_health_checks_identity_and_heartbeat(tmp_path):
    settings = Settings(_env_file=None, state_dir=tmp_path)
    path, record = _worker_registration(settings)
    assert (
        probe_component_identity("queue-worker", mode="local", settings=settings)["health"]
        == "ready"
    )
    record["heartbeatAt"] = "2000-01-01T00:00:00+00:00"
    path.write_text(json.dumps(record), encoding="utf-8")
    assert (
        probe_component_identity("queue-worker", mode="local", settings=settings)["health"]
        == "not_ready"
    )
    record["processKey"] = "reused-pid"
    managed_worker.write_registration(path, record)
    assert (
        probe_component_identity("queue-worker", mode="local", settings=settings)["health"]
        == "not_ready"
    )


def test_stop_requires_exact_worker_identity(tmp_path):
    settings = Settings(_env_file=None, state_dir=tmp_path)
    path, record = _worker_registration(settings)
    with pytest.raises(supervisor.SupervisorError, match="matches"):
        supervisor.stop_owned_component(
            "queue-worker",
            settings=settings,
            identity={"registrationId": record["registrationId"], "processKey": "wrong"},
        )
    assert not path.with_suffix(".stop.json").exists()
    result = supervisor.stop_owned_component(
        "queue-worker", settings=settings, identity=record, timeout_seconds=0
    )
    assert result["stopRequested"] is True
    assert result["stopped"] is False
    assert managed_worker.stop_requested(path, record) is True
    assert managed_worker.stop_requested(path, {**record, "processKey": "different"}) is False


def test_supervisor_uses_registered_entry_without_secret_argv(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        state_dir=tmp_path,
        queue_database_url="postgresql+psycopg://worker:secret@localhost/test",
    )
    launch = Mock(return_value=SimpleNamespace(pid=12345))
    monkeypatch.setattr(supervisor.subprocess, "Popen", launch)
    result = supervisor.start_owned_component("queue-worker", mode="dev", settings=settings)
    assert result["state"] == "starting"
    args = launch.call_args.args[0]
    assert args[1:4] == ["-m", "agentforge.runtime.managed_worker", "queue-worker"]
    assert "secret" not in repr(args)
    assert launch.call_args.kwargs["env"]["AGENTFORGE_QUEUE_DATABASE_URL"].endswith(
        "@localhost/test"
    )
    assert launch.call_args.kwargs.get("shell", False) is False


@pytest.mark.asyncio
async def test_managed_runtime_registers_and_stops_cooperatively(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    import procrastinate.worker

    import agentforge.queue.app as queue_app

    stopped = asyncio.Event()

    class TestWorker:
        def __init__(self, **kwargs):
            self.worker_id = None

        async def run(self):
            self.worker_id = 42
            await stopped.wait()

        def stop(self):
            stopped.set()

    @asynccontextmanager
    async def opened():
        yield

    app = SimpleNamespace(open_async=opened, perform_import_paths=lambda: None)
    monkeypatch.setattr(queue_app, "build_queue_app", lambda *a, **k: app)
    monkeypatch.setattr(procrastinate.worker, "Worker", TestWorker)
    settings = Settings(_env_file=None, state_dir=tmp_path)
    registration_id = "b" * 32
    path = managed_worker.registration_path(settings, "queue-worker", registration_id)
    task = asyncio.create_task(
        managed_worker.run_managed_worker(settings, "queue-worker", registration_id)
    )
    try:
        for _ in range(40):
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record["state"] == "running":
                    break
            await asyncio.sleep(0.025)
        else:
            raise AssertionError("worker never registered ready")
        assert record["workerId"] == 42
        assert record["processKey"] == current_process_key()
        path.with_suffix(".stop.json").write_text(json.dumps(record), encoding="utf-8")
        await asyncio.wait_for(task, timeout=3)
        assert json.loads(path.read_text(encoding="utf-8"))["state"] == "stopped"
    finally:
        stopped.set()
        if not task.done():
            await asyncio.wait_for(task, timeout=3)


@pytest.mark.parametrize("fails", [False, True])
def test_dispatcher_disposes_database_engine(monkeypatch, fails):
    from agentforge.queue import dispatcher

    engine = Mock()
    monkeypatch.setattr(dispatcher, "create_database_engine", lambda _: engine)
    dispatch = (
        Mock(side_effect=RuntimeError("test failure"))
        if fails
        else Mock(return_value={"claimed": 0})
    )
    monkeypatch.setattr(dispatcher, "_dispatch_with_engine", dispatch)
    if fails:
        with pytest.raises(RuntimeError, match="test failure"):
            dispatcher.dispatch_once(Settings(_env_file=None))
    else:
        assert dispatcher.dispatch_once(Settings(_env_file=None)) == {"claimed": 0}
    engine.dispose.assert_called_once()


def test_supervisor_does_not_infer_exit_from_missing_registration(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, state_dir=tmp_path)
    path, record = _worker_registration(settings)
    monkeypatch.setattr(
        supervisor, "worker_identities", lambda *a: [{**record, "identityVerified": True}]
    )
    ticks = iter([0, 0.1, 2])
    monkeypatch.setattr(
        supervisor, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None)
    )
    monkeypatch.setattr(supervisor, "inspect_process_identity", lambda *a: None)
    path.unlink()
    result = supervisor.stop_owned_component(
        "queue-worker", settings=settings, identity=record, timeout_seconds=1
    )
    assert result["stopped"] is False


def test_maintenance_lock_never_signals_pid_and_uses_stable_pg_key(tmp_path, monkeypatch):
    import psycopg

    from agentforge.operations import locks

    settings = Settings(_env_file=None, state_dir=tmp_path)
    monkeypatch.setattr(locks.os, "kill", Mock(side_effect=AssertionError("must not signal PID")))
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = (True,)
    monkeypatch.setattr(psycopg, "connect", Mock(return_value=connection))
    lock = locks.acquire_maintenance_lock(
        settings,
        installation_id="installation_test",
        database_url="postgresql+psycopg://migrator@localhost/isolated",
    )
    try:
        key = connection.execute.call_args.args[1][0]
        expected = int.from_bytes(
            hashlib.sha256(b"installation_test").digest()[:8], "big", signed=True
        )
        assert key == expected
        with pytest.raises(locks.MaintenanceLockError):
            locks.acquire_maintenance_lock(
                settings, installation_id="installation_test", database_url=""
            )
    finally:
        lock.release()
    again = locks.acquire_maintenance_lock(
        settings, installation_id="installation_test", database_url=""
    )
    again.release()
