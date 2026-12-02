"""Owned component start/stop supervision (D19-05)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from typing import Any

from agentforge.core.config import Settings
from agentforge.runtime.health import probe_component_identity, worker_identities
from agentforge.runtime.instance import inspect_process_identity
from agentforge.runtime.managed_worker import WORKER_COMPONENTS, registration_path
from agentforge.runtime.ownership import classify_component, ownership_policy


class SupervisorError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def start_owned_component(
    component_id: str, *, mode: str, settings: Settings | None = None
) -> dict[str, Any]:
    if classify_component(component_id) == "external":
        raise SupervisorError(
            "external_component",
            f"refusing to start/stop external component {component_id}",
        )
    config = settings or Settings()
    probe = probe_component_identity(component_id, mode=mode, settings=config)
    if probe["health"] == "not_implemented":
        raise SupervisorError(
            "unsupported",
            f"component {component_id} is not_implemented in mode={mode}",
        )
    if component_id == "api":
        return {
            "id": component_id,
            "started": False,
            "detail": "API is started by agentforge start foreground process, not supervisor spawn",
        }
    if component_id not in WORKER_COMPONENTS:
        raise SupervisorError("unsupported", f"{component_id} runs inside the API/control worker")
    if probe["health"] == "ready":
        return {"id": component_id, "started": False, "detail": "verified worker already running"}
    # Configuration validation only; starting a worker never creates a database or runs migrations.
    try:
        config.require_queue_database_url()
    except ValueError as exc:
        raise SupervisorError("configuration_required", "Queue database URL is required") from exc
    registration_id = uuid.uuid4().hex
    path = registration_path(config, component_id, registration_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["AGENTFORGE_STATE_DIR"] = str(config.state_dir.resolve())
    env["AGENTFORGE_RUN_MODE"] = mode
    # Pass in-memory configuration to the child without credentials in argv/logs.
    if config.database_url is not None:
        env["AGENTFORGE_DATABASE_URL"] = config.database_url.get_secret_value()
    if config.queue_database_url is not None:
        env["AGENTFORGE_QUEUE_DATABASE_URL"] = config.queue_database_url.get_secret_value()
    if config.internal_signing_key is not None:
        env["AGENTFORGE_INTERNAL_SIGNING_KEY"] = config.internal_signing_key.get_secret_value()
    env["AGENTFORGE_BUILTIN_EXECUTOR_ENABLED"] = str(config.builtin_executor_enabled).lower()
    env["AGENTFORGE_EXPECTED_ALEMBIC_REVISION"] = config.expected_alembic_revision
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        kwargs.update(startupinfo=info, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    with path.with_suffix(".log").open("ab") as log:
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "agentforge.runtime.managed_worker",
                    component_id,
                    registration_id,
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                env=env,
                **kwargs,
            )
        except OSError as exc:
            raise SupervisorError("launch_failed", "Owned worker could not be launched") from exc
    return {
        "id": component_id,
        "started": True,
        "state": "starting",
        "pid": process.pid,
        "registrationId": registration_id,
        "detail": "Await database registration and heartbeat",
    }


def stop_owned_component(
    component_id: str,
    *,
    force: bool = False,
    identity: dict[str, Any] | None = None,
    settings: Settings | None = None,
    timeout_seconds: float = 5,
) -> dict[str, Any]:
    policy = ownership_policy()
    if component_id in policy["neverStop"] or classify_component(component_id) == "external":
        raise SupervisorError(
            "refuse_stop_external",
            f"will not stop {component_id}",
        )
    if identity is None or not identity.get("processKey"):
        raise SupervisorError(
            "identity_required",
            "refusing to stop without verified processKey/container identity",
        )
    config = settings or Settings()
    candidates = worker_identities(config, component_id)
    owned = next(
        (
            r
            for r in candidates
            if r.get("registrationId") == identity.get("registrationId")
            and r["processKey"] == identity["processKey"]
            and r["identityVerified"]
        ),
        None,
    )
    if owned is None:
        raise SupervisorError("identity_mismatch", "No live owned worker matches this identity")
    path = registration_path(config, component_id, owned["registrationId"])
    request = path.with_suffix(".stop.json")
    temporary = request.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"registrationId": owned["registrationId"], "processKey": owned["processKey"]}),
        encoding="utf-8",
    )
    temporary.replace(request)
    deadline = time.monotonic() + min(max(timeout_seconds, 0), 30)
    while time.monotonic() < deadline:
        if inspect_process_identity(owned["pid"], owned["processKey"]) is False:
            return {
                "id": component_id,
                "stopped": True,
                "forced": False,
                "detail": "Owned worker process exited; inspect drain separately",
            }
        time.sleep(0.1)
    # Native force termination needs OS handle ownership; never fall back to PID/name kills.
    return {
        "id": component_id,
        "stopped": False,
        "stopRequested": True,
        "forceRequested": force,
        "detail": "Cooperative stop requested; active jobs may still be draining",
    }


def probe_component_identity_public(component_id: str, *, mode: str) -> dict[str, Any]:
    return probe_component_identity(component_id, mode=mode)
