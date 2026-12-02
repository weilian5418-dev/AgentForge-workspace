"""Typer CLI: bootstrap, lifecycle, auth, diagnostics (BE-03)."""

from __future__ import annotations

import json
import signal
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
import uvicorn
from pydantic import ValidationError

from agentforge import __version__
from agentforge.core.config import Settings
from agentforge.core.credentials import (
    CredentialError,
    initialize_token,
    list_credential_status,
    read_token,
    revoke_credential,
    rotate_token,
)
from agentforge.core.exit_codes import (
    AUTH_FAILURE,
    CONFIG_ERROR,
    DEPENDENCY_UNAVAILABLE,
    FAILURE,
    OK,
    TIMEOUT,
)
from agentforge.observability.logging import configure_logging
from agentforge.runtime.components import component_status_snapshot
from agentforge.runtime.control import (
    admits_new_work,
    apply_admission,
    read_admission,
    write_admission,
)
from agentforge.runtime.doctor import run_doctor
from agentforge.runtime.drain import collect_drain_coordination
from agentforge.runtime.instance import (
    InstanceError,
    InstanceLock,
    PlatformInstance,
    clear_runtime_record,
    force_terminate_process,
    matches_managed_process,
    read_runtime_record,
    write_runtime_record,
)

app = typer.Typer(no_args_is_help=True, help="AgentForge Python backend")
auth_app = typer.Typer(help="Local credential lifecycle")
grant_app = typer.Typer(help="Local directory authorization (BE-04)")
project_app = typer.Typer(help="Project registration helpers (BE-04)")
provider_app = typer.Typer(help="Model provider / sync calls (D01)")
queue_app = typer.Typer(help="Outbox dispatcher / queue worker (D02)")
agent_app = typer.Typer(help="Agent product discovery / profiles (D03)")
approval_app = typer.Typer(help="Action authorization / native approval (D04)")
runner_app = typer.Typer(help="Controlled Runner operations (D05)")
artifact_app = typer.Typer(help="Artifact bus freeze/verify/publish (D06)")
document_app = typer.Typer(help="Markdown / PPTX document checks (D13)")
retrieval_app = typer.Typer(help="Versioned retrieval / context helpers (D14)")
template_app = typer.Typer(help="Collaboration template import / preview / apply (D15)")
tools_app = typer.Typer(help="MCP tool servers / prepare / decide (D16)")
builtin_app = typer.Typer(help="Optional platform builtin executor (D17 / BE-13)")
observability_app = typer.Typer(help="Metrics / alerts / resource admission (D18)")
alerts_app = typer.Typer(help="Alert list / ack (D18)")
eval_app = typer.Typer(help="Evaluation plans / reports (D18)")
capacity_app = typer.Typer(help="Capacity experiment plans (D18)")
cleanup_app = typer.Typer(help="Cleanup preview / status (D18)")
release_app = typer.Typer(help="Release manifest inspect (D19)")
install_app = typer.Typer(help="Ordinary-user install / initialize (D19)")
components_app = typer.Typer(help="Owned component status / probes (D19)")
gate_app = typer.Typer(help="Maintenance gate / resume (D19)")
backup_app = typer.Typer(help="Backup plan / policy preview (D19) — no auto dump")
restore_app = typer.Typer(help="Isolated restore plan (D19) — no auto pg_restore")
upgrade_app = typer.Typer(help="Upgrade plan / failed recovery (D19)")
rotate_app = typer.Typer(help="Secret rotation plan (D19) — no secret material")
ops_app = typer.Typer(help="Combined ops status / isolated drill (D19)")
qa_app = typer.Typer(help="Release QA scope / candidate / gate / campaign (D20)")
git_app = typer.Typer(help="Git worktrees / snapshots / integrate (D07)")
run_app = typer.Typer(help="Runs / plan propose / confirm (D08)")
recovery_app = typer.Typer(help="Recovery cases / decisions (D11)")
driver_app = typer.Typer(help="Driver maintenance / sweep (D11)")
app.add_typer(auth_app, name="auth")
app.add_typer(grant_app, name="grant")
app.add_typer(project_app, name="project")
app.add_typer(provider_app, name="provider")
app.add_typer(queue_app, name="queue")
app.add_typer(agent_app, name="agent")
app.add_typer(approval_app, name="approval")
app.add_typer(runner_app, name="runner")
app.add_typer(artifact_app, name="artifact")
app.add_typer(document_app, name="document")
app.add_typer(retrieval_app, name="retrieval")
app.add_typer(template_app, name="template")
app.add_typer(tools_app, name="tools")
app.add_typer(builtin_app, name="builtin")
app.add_typer(observability_app, name="observability")
app.add_typer(alerts_app, name="alerts")
app.add_typer(eval_app, name="eval")
app.add_typer(capacity_app, name="capacity")
app.add_typer(cleanup_app, name="cleanup")
app.add_typer(release_app, name="release")
app.add_typer(install_app, name="install")
app.add_typer(components_app, name="components")
app.add_typer(gate_app, name="gate")
app.add_typer(backup_app, name="backup")
app.add_typer(restore_app, name="restore")
app.add_typer(upgrade_app, name="upgrade")
app.add_typer(rotate_app, name="rotate")
app.add_typer(ops_app, name="ops")
app.add_typer(qa_app, name="qa")
app.add_typer(git_app, name="git")
app.add_typer(run_app, name="run")
app.add_typer(recovery_app, name="recovery")
app.add_typer(driver_app, name="driver")


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError:
        typer.echo(
            "Invalid configuration; check environment variables and .env (values redacted).",
            err=True,
        )
        raise typer.Exit(CONFIG_ERROR) from None


def emit(payload: Any, *, as_json: bool, human: str | None = None) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    elif human is not None:
        typer.echo(human)
    else:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command()
def version(json_out: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Print application and protocol versions."""
    payload = {"version": __version__, "schemaVersion": "1", "protocol": "api/v1"}
    emit(payload, as_json=json_out, human=__version__)


@app.command()
def init(json_out: bool = typer.Option(False, "--json")) -> None:
    """Initialize local state directory and identity; does not reset existing credentials."""
    settings = load_settings()
    try:
        created = initialize_token(settings)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    payload = {
        "created": created,
        "stateDir": str(settings.state_dir),
        "message": (
            "Local credentials initialized." if created else "Local credentials already configured."
        ),
    }
    emit(payload, as_json=json_out, human=str(payload["message"]))


@app.command()
def start(
    json_out: bool = typer.Option(False, "--json"),
    mode: str | None = typer.Option(None, "--mode", help="dev|local|hosted"),
) -> None:
    """Acquire instance lock and start the API in the foreground."""
    settings = load_settings()
    if mode is not None:
        if mode not in {"dev", "local", "hosted"}:
            typer.echo("Invalid --mode; use dev, local, or hosted", err=True)
            raise typer.Exit(CONFIG_ERROR)
        object.__setattr__(settings, "run_mode", mode)
    if settings.run_mode == "hosted":
        typer.echo("hosted mode is managed by OPS-01; use deployment tooling", err=True)
        raise typer.Exit(CONFIG_ERROR)
    if settings.run_mode == "local":
        missing = [
            row["id"]
            for row in component_status_snapshot("local", settings=settings)
            if row["state"] != "running" and row["id"] in {"graph-driver", "queue-worker", "runner"}
        ]
        typer.echo(
            "local mode components not verified running: "
            + ", ".join(missing)
            + "; starting control API only is not full-stack readiness",
            err=True,
        )
    try:
        initialize_token(settings)
        read_token(settings)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(AUTH_FAILURE) from None

    lock = InstanceLock(settings)
    try:
        lock.acquire()
    except InstanceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(exc.exit_code) from None

    from agentforge.operations.gates import start_may_open_admission

    may_open, open_reason = start_may_open_admission(settings)
    if may_open:
        write_admission(settings, "open")
    else:
        write_admission(settings, "blocked")
        typer.echo(
            f"start refused automatic admission=open ({open_reason}); "
            "control API may run blocked until explicit resume",
            err=True,
        )
    record = PlatformInstance(
        instance_id=lock.instance_id,
        pid=__import__("os").getpid(),
        started_at=lock.started_at,
        host=settings.host,
        port=settings.port,
        run_mode=settings.run_mode,
        stage="starting",
        version=__version__,
        components=component_status_snapshot(settings.run_mode),
        process_key=lock.process_key,
    )
    write_runtime_record(settings, record)
    configure_logging(settings.log_level)
    settings.log_path.parent.mkdir(parents=True, exist_ok=True)
    if json_out:
        emit(
            {
                "instanceId": record.instance_id,
                "baseUrl": settings.base_url,
                "runMode": settings.run_mode,
                "stage": "starting",
            },
            as_json=True,
        )
    else:
        typer.echo(f"AgentForge API: {settings.base_url}/api/v1/health", err=True)

    from agentforge.api.app import create_app

    api = create_app(settings)
    server = uvicorn.Server(
        uvicorn.Config(
            api,
            host=settings.host,
            port=settings.port,
            log_level=settings.log_level.lower(),
            access_log=False,
            proxy_headers=False,
        )
    )

    def _request_shutdown() -> None:
        write_admission(settings, "drain")
        record.stage = "draining"
        write_runtime_record(settings, record)
        server.should_exit = True

    api.state.request_shutdown = _request_shutdown

    def _on_signal(signum: int, frame: Any) -> None:  # noqa: ARG001
        _request_shutdown()

    signal.signal(signal.SIGINT, _on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_signal)

    record.stage = "running"
    write_runtime_record(settings, record)
    try:
        server.run()
    finally:
        record.stage = "stopped"
        write_runtime_record(settings, record)
        lock.release()
        clear_runtime_record(settings)
        # Do not force-open after stop when maintenance/restore gate still blocks.
        from agentforge.operations.gates import start_may_open_admission

        may_open_after, _reason = start_may_open_admission(settings)
        if may_open_after:
            write_admission(settings, "open")
        else:
            write_admission(settings, "blocked")


@app.command()
def status(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show instance and component status without starting services."""
    settings = load_settings()
    record = read_runtime_record(settings)
    admission = read_admission(settings)
    if record is None or not matches_managed_process(record):
        payload = {
            "state": "stopped",
            "admission": admission,
            "runMode": settings.run_mode,
            "components": component_status_snapshot(settings.run_mode),
            "message": "No live managed API instance",
        }
        emit(payload, as_json=json_out)
        raise typer.Exit(OK)

    try:
        token = read_token(settings)
        with httpx.Client(base_url=settings.base_url, timeout=8, trust_env=False) as client:
            response = client.get(
                "/api/v1/capabilities", headers={"Authorization": f"Bearer {token}"}
            )
            response.raise_for_status()
            capabilities = response.json()
    except CredentialError:
        typer.echo("Authentication failed while querying status", err=True)
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError:
        unknown: dict[str, Any] = {
            "state": "unknown",
            "instanceId": record.instance_id,
            "pid": record.pid,
            "admission": admission,
            "message": "Runtime record exists but API could not be queried",
        }
        emit(unknown, as_json=json_out)
        raise typer.Exit(FAILURE) from None

    running: dict[str, Any] = {
        "state": "running",
        "instanceId": record.instance_id,
        "pid": record.pid,
        "startedAt": record.started_at,
        "admission": admission,
        "acceptingWork": admits_new_work(admission),
        "runMode": settings.run_mode,
        "capabilities": capabilities,
    }
    emit(running, as_json=json_out)


@app.command()
def doctor(
    require_database: bool = typer.Option(False, "--require-database"),
    level: str = typer.Option("default", "--level", help="default|local"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Diagnose configuration; never auto-repair, install, call models, or start services."""
    if level not in {"default", "local"}:
        typer.echo("Invalid --level", err=True)
        raise typer.Exit(CONFIG_ERROR)
    settings = load_settings()
    report = run_doctor(settings, require_database=require_database, level=level)  # type: ignore[arg-type]
    emit(report, as_json=True if json_out else True)
    if report["requiredFailed"]:
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)


@app.command()
def drain(
    json_out: bool = typer.Option(False, "--json"),
    timeout_seconds: float = typer.Option(15.0, "--timeout"),
) -> None:
    """Stop accepting new platform work and report agent drain coordination.

    Writing the admission flag alone is **not** proof that all agent work stopped.
    """
    settings = load_settings()
    record = read_runtime_record(settings)
    if record is None or not matches_managed_process(record):
        typer.echo("No running managed instance to drain", err=True)
        raise typer.Exit(FAILURE)
    payload = apply_admission(settings, "drain", reason="cli_drain")
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if read_admission(settings) == "drain":
            coordination = collect_drain_coordination(settings)
            emit(
                {
                    "admission": "drain",
                    "updatedAt": payload.get("updatedAt")
                    or (payload.get("file") or {}).get("updatedAt"),
                    "acceptingWork": False,
                    "platformAdmissionSet": True,
                    "admissionAuthority": payload.get("authority"),
                    "drainComplete": coordination["drainComplete"],
                    "verification": coordination["verification"],
                    "pendingAgentInstances": coordination["pendingAgentInstances"],
                    "unconfirmedSideEffects": coordination["unconfirmedSideEffects"],
                    "unknownOperations": coordination.get("unknownOperations", []),
                    "message": coordination["message"],
                },
                as_json=json_out,
            )
            # Admission flag set is not proof agents stopped.
            raise typer.Exit(OK if coordination["drainComplete"] else FAILURE)
        time.sleep(0.05)
    typer.echo("Drain acknowledgment timed out", err=True)
    raise typer.Exit(TIMEOUT)


@app.command()
def stop(
    force: bool = typer.Option(False, "--force"),
    timeout_seconds: float = typer.Option(20.0, "--timeout"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Drain then stop the managed API process via local control API."""
    settings = load_settings()
    record = read_runtime_record(settings)
    if record is None:
        emit({"state": "stopped", "message": "No runtime record"}, as_json=json_out)
        raise typer.Exit(OK)
    if not matches_managed_process(record):
        clear_runtime_record(settings)
        emit(
            {"state": "stopped", "message": "Stale runtime record cleared; no process stopped"},
            as_json=json_out,
        )
        raise typer.Exit(OK)

    write_admission(settings, "drain")
    try:
        token = read_token(settings)
        with httpx.Client(base_url=settings.base_url, timeout=5.0, trust_env=False) as client:
            response = client.post(
                "/api/v1/control/shutdown",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "instanceId": record.instance_id,
                    "force": force,
                    "platformOnly": settings.database_url is None,
                },
            )
        if response.status_code == 409:
            body = response.json()
            emit(
                {
                    "state": "drain_incomplete",
                    "instanceId": record.instance_id,
                    "shutdown": body,
                    "message": body.get("message")
                    or "Agent drain coordination incomplete; not stopping API",
                },
                as_json=json_out,
            )
            if not force:
                raise typer.Exit(FAILURE)
        elif response.status_code != 200:
            typer.echo(
                f"Graceful shutdown request failed: HTTP {response.status_code}",
                err=True,
            )
            if not force:
                raise typer.Exit(FAILURE)
    except CredentialError:
        typer.echo("Authentication failed while requesting shutdown", err=True)
        if not force:
            raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(f"Could not reach managed API for shutdown: {type(exc).__name__}", err=True)
        if not force:
            raise typer.Exit(FAILURE) from None

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        current = read_runtime_record(settings)
        if current is None or not matches_managed_process(current):
            # Process gone or record stale — always clear leftover runtime files.
            clear_runtime_record(settings)
            emit({"state": "stopped", "instanceId": record.instance_id}, as_json=json_out)
            raise typer.Exit(OK)
        time.sleep(0.1)

    if force:
        force_terminate_process(record)
        time.sleep(0.5)
        if matches_managed_process(record):
            typer.echo(
                json.dumps(
                    {
                        "state": "force_stop_incomplete",
                        "instanceId": record.instance_id,
                        "unconfirmed": ["process_still_alive"],
                    }
                ),
                err=True,
            )
            raise typer.Exit(TIMEOUT)
        clear_runtime_record(settings)
        emit(
            {"state": "stopped", "forced": True, "instanceId": record.instance_id},
            as_json=json_out,
        )
        raise typer.Exit(OK)

    typer.echo(
        json.dumps(
            {
                "state": "stop_timeout",
                "instanceId": record.instance_id,
                "unconfirmed": ["process_exit"],
            }
        ),
        err=True,
    )
    raise typer.Exit(TIMEOUT)


@app.command()
def logs(
    tail: int = typer.Option(100, "--tail", min=1, max=5000),
    follow: bool = typer.Option(False, "--follow"),
) -> None:
    """Read current instance log file if present."""
    settings = load_settings()
    path = settings.log_path
    if not path.exists():
        typer.echo("No log file yet", err=True)
        raise typer.Exit(FAILURE)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[-tail:]:
        typer.echo(line)
    if follow:
        typer.echo("--follow is best-effort; reopen logs after rotation", err=True)


@app.command("export-contracts")
def export_contracts(output: Path = Path("schemas")) -> None:
    """Export OpenAPI and contract JSON Schemas without reading credentials."""
    from agentforge.contracts.export import export_contract_documents

    count = export_contract_documents(output)
    typer.echo(f"Exported {count} contracts.")


@auth_app.command("status")
def auth_status(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show credential ids and expiry; never print the token."""
    settings = load_settings()
    try:
        payload = list_credential_status(settings)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(AUTH_FAILURE) from None
    emit(payload, as_json=json_out)


@auth_app.command("rotate")
def auth_rotate(json_out: bool = typer.Option(False, "--json")) -> None:
    """Rotate local credentials; running API reloads verification records."""
    settings = load_settings()
    try:
        result = rotate_token(settings)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(AUTH_FAILURE) from None
    emit(
        {
            "rotated": True,
            "credentialId": result["credentialId"],
            "version": result["version"],
            "revokedCredentialId": result["revokedCredentialId"],
        },
        as_json=json_out,
        human="Credentials rotated; token value not printed.",
    )


@auth_app.command("revoke")
def auth_revoke(
    credential_id: str = typer.Argument(..., help="Credential id to revoke"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Revoke a credential id; does not mint a replacement."""
    settings = load_settings()
    try:
        revoke_credential(settings, credential_id)
    except CredentialError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(AUTH_FAILURE) from None
    emit({"revoked": credential_id}, as_json=json_out, human=f"Revoked {credential_id}")


@grant_app.command("create")
def grant_create(
    root_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Create a directory grant from an explicit local path confirmation (not via public API)."""
    from agentforge.contracts.grants import DirectoryGrantCreateRequest
    from agentforge.projects.grants import GrantError, create_directory_grant
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            grant = create_directory_grant(
                uow.session,
                DirectoryGrantCreateRequest.model_validate({"rootPath": str(root_path.resolve())}),
            )
            payload = grant.model_dump(mode="json", by_alias=True)
    except GrantError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Grant {payload.get('grantId')} for {root_path}")


@grant_app.command("revoke")
def grant_revoke(
    grant_id: str = typer.Argument(..., help="Directory grant id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Revoke a directory grant and mark dependent projects."""
    from agentforge.projects.grants import GrantError, revoke_directory_grant
    from agentforge.projects.service import ProjectService
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            grant = revoke_directory_grant(uow.session, grant_id)
            affected = ProjectService(uow.session, settings).on_grant_revoked(grant_id)
            payload = {
                **grant.model_dump(mode="json", by_alias=True),
                "affectedProjects": affected,
                "note": (
                    "New reads and dispatch are blocked; already-running external agents "
                    "are not claimed stopped by this update"
                ),
            }
    except GrantError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Revoked {grant_id}; projects={affected}")


@project_app.command("register")
def project_register(
    grant_id: str = typer.Option(..., "--grant-id", help="Active directory grant id"),
    display_name: str | None = typer.Option(None, "--name"),
    dirty_policy: str = typer.Option("committed_only", "--dirty-policy"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Register a project from a valid grant (same rules as POST /projects)."""
    from agentforge.contracts.projects import ProjectCreateRequest
    from agentforge.projects.service import ProjectError, ProjectService
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            body: dict[str, object] = {
                "directoryGrantId": grant_id,
                "dirtyPolicy": dirty_policy,
            }
            if display_name is not None:
                body["displayName"] = display_name
            result = ProjectService(uow.session, settings).register(
                ProjectCreateRequest.model_validate(body)
            )
            payload = result.model_dump(mode="json", by_alias=True)
    except ProjectError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Project {payload.get('id')}")


@provider_app.command("credential")
def provider_credential(
    secret: str | None = typer.Option(
        None,
        "--secret",
        help="Deprecated: leaks into shell history. Prefer prompt or --stdin.",
        hidden=True,
    ),
    from_stdin: bool = typer.Option(False, "--stdin", help="Read secret from stdin"),
    label: str | None = typer.Option(None, "--label"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Register a model credential ref; secret never printed back (F09)."""
    import sys

    from agentforge.models.credentials import ModelCredentialStore

    settings = load_settings()
    if secret:
        typer.echo(
            "Warning: --secret is deprecated and may enter shell history; use prompt or --stdin.",
            err=True,
        )
        value = secret
    elif from_stdin:
        value = sys.stdin.read().strip()
    else:
        value = typer.prompt("Model API secret", hide_input=True)
    if not value:
        typer.echo("Empty secret rejected", err=True)
        raise typer.Exit(FAILURE)
    try:
        meta = ModelCredentialStore(settings).register(value, label=label)
    except Exception as exc:  # noqa: BLE001
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    emit(meta, as_json=json_out, human=f"credentialRef={meta['credentialRef']}")


@provider_app.command("create")
def provider_create(
    adapter_type: str = typer.Option(..., "--adapter-type"),
    base_url: str = typer.Option(..., "--base-url"),
    model_id: str = typer.Option(..., "--model-id"),
    auth_mode: str = typer.Option("none", "--auth-mode"),
    credential_ref: str | None = typer.Option(None, "--credential-ref"),
    label: str | None = typer.Option(None, "--label"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Create a provider profile (does not call the model)."""
    from agentforge.contracts.providers import ProviderCreateRequest
    from agentforge.models.gateway import ModelGateway, ModelGatewayError
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    body: dict[str, object] = {
        "adapterType": adapter_type,
        "baseUrl": base_url,
        "modelId": model_id,
        "authMode": auth_mode,
    }
    if credential_ref:
        body["credentialRef"] = credential_ref
    if label:
        body["label"] = label
    try:
        with unit_of_work_connection(engine) as uow:
            result = ModelGateway(uow.session, settings).create_provider(
                ProviderCreateRequest.model_validate(body)
            )
            payload = result.model_dump(mode="json", by_alias=True)
    except ModelGatewayError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Provider {payload.get('providerId')}")


@provider_app.command("grant")
def provider_grant(
    provider_id: str = typer.Option(..., "--provider-id"),
    purpose: str = typer.Option(..., "--purpose"),
    max_calls: int = typer.Option(3, "--max-calls"),
    budget_account_id: str | None = typer.Option(None, "--budget-account-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Issue a model authorization grant for sync calls/probes."""
    from agentforge.contracts.providers import ModelAuthorizationGrantCreateRequest
    from agentforge.models.gateway import ModelGateway, ModelGatewayError
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    body: dict[str, object] = {
        "providerId": provider_id,
        "purpose": purpose,
        "maxCalls": max_calls,
    }
    if budget_account_id:
        body["budgetAccountId"] = budget_account_id
    try:
        with unit_of_work_connection(engine) as uow:
            result = ModelGateway(uow.session, settings).create_grant(
                ModelAuthorizationGrantCreateRequest.model_validate(body)
            )
            payload = result.model_dump(mode="json", by_alias=True)
    except ModelGatewayError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Grant {payload.get('grantId')}")


@provider_app.command("call")
def provider_call(
    provider_id: str = typer.Option(..., "--provider-id"),
    grant_id: str = typer.Option(..., "--grant-id"),
    purpose: str = typer.Option(..., "--purpose"),
    message: str = typer.Option(..., "--message"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Synchronous controlled model call (consumes grant/budget)."""
    from agentforge.contracts.providers import ModelCallCreateRequest
    from agentforge.models.gateway import ModelGateway, ModelGatewayError
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    body = {
        "providerId": provider_id,
        "grantId": grant_id,
        "purpose": purpose,
        "messages": [{"role": "user", "content": message}],
        "idempotencyKey": idempotency_key,
    }
    try:
        with unit_of_work_connection(engine) as uow:
            result = ModelGateway(uow.session, settings).invoke(
                ModelCallCreateRequest.model_validate(body)
            )
            payload = result.model_dump(mode="json", by_alias=True)
    except ModelGatewayError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"Call {payload.get('callId')} status={payload.get('status')}",
    )


@queue_app.command("dispatch")
def queue_dispatch(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Claim due outbox rows, enqueue Procrastinate jobs, confirm tokens."""
    from agentforge.queue.dispatcher import dispatch_once

    settings = load_settings()
    try:
        settings.require_queue_database_url()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(CONFIG_ERROR) from None
    try:
        result = dispatch_once(settings, limit=limit)
    except Exception as exc:  # noqa: BLE001
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        result,
        as_json=json_out,
        human=(
            f"claimed={result['claimed']} enqueued={result['enqueued']} failed={result['failed']}"
        ),
    )


@queue_app.command("work")
def queue_work(
    control: bool = typer.Option(False, "--control", help="Trusted collaboration driver queue"),
    once: bool = typer.Option(False, "--once", help="Process available jobs then exit"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Run the model-operation worker (uses API/driver DB credentials)."""
    from agentforge.queue.app import open_app
    from agentforge.queue.constants import CONTROL_QUEUE_NAME, DEFAULT_QUEUE_NAME, DRIVER_QUEUE_NAME

    settings = load_settings()
    try:
        settings.require_queue_database_url()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(CONFIG_ERROR) from None
    try:
        if control:
            from agentforge.queue.control_identity import require_control_role
            from agentforge.storage.database import check_database, create_database_engine

            engine = create_database_engine(settings)
            if engine is None:
                raise ValueError("Control database URL is required")
            try:
                require_control_role(engine)
                if (
                    check_database(
                        engine, expected_revision=settings.expected_alembic_revision
                    ).status
                    != "available"
                ):
                    raise ValueError(
                        "Apply and verify migrations before running the control driver"
                    )
            finally:
                engine.dispose()
        app_q = open_app(settings, async_worker=True)
    except Exception as exc:  # noqa: BLE001
        typer.echo(str(exc), err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE) from None
    try:
        # psycopg async cannot use Windows ProactorEventLoop.
        import asyncio
        import sys

        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        if once:
            # Single fetch cycle — suitable for supervised ticks / tests.
            app_q.run_worker(
                queues=[CONTROL_QUEUE_NAME, DRIVER_QUEUE_NAME] if control else [DEFAULT_QUEUE_NAME],
                wait=False,
                install_signal_handlers=False,
            )
        else:
            app_q.run_worker(
                queues=[CONTROL_QUEUE_NAME, DRIVER_QUEUE_NAME] if control else [DEFAULT_QUEUE_NAME]
            )
    finally:
        try:
            app_q.close()
        except NotImplementedError:
            # Async connector has no sync close(); worker shutdown already closed the pool.
            pass
    emit({"status": "stopped"}, as_json=json_out, human="queue worker stopped")


@queue_app.command("replay")
def queue_replay(
    operation_id: str = typer.Argument(..., help="Async operation id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Manual replay when ledger proves no uncertain side effects."""
    from agentforge.queue.operations import OperationError, get_operation, request_manual_replay
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            request_manual_replay(uow.session, operation_id)
            payload = get_operation(uow.session, operation_id).model_dump(
                mode="json", by_alias=True
            )
    except OperationError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"Replay accepted for {operation_id}")


@agent_app.command("summary")
def agent_summary(
    environment_id: str = typer.Option("local", "--environment-id"),
    run_id: str | None = typer.Option(None, "--run-id"),
    required_capability: Annotated[
        list[str] | None, typer.Option("--required-capability", help="Repeatable capability filter")
    ] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Agent inventory summary (products/profiles/instances). Not Run.sequence."""
    from agentforge.queries.agents import build_agent_summary
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    with unit_of_work_connection(engine) as uow:
        summary = build_agent_summary(
            uow.session,
            environment_id=environment_id,
            run_id=run_id,
            required_capabilities=required_capability,
        )
    payload = summary.model_dump(mode="json", by_alias=True)
    counts = summary.counts
    emit(
        payload,
        as_json=json_out,
        human=(
            f"products={counts.discovered_product_count} "
            f"schedulable={counts.schedulable_profile_count} "
            f"activeInstances={counts.active_instance_count} "
            f"rev={counts.inventory_revision}"
        ),
    )


@agent_app.command("discover")
def agent_discover(
    persist: bool = typer.Option(True, "--persist/--no-persist"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Passive discover candidate agent installs; does not start sessions."""
    from agentforge.discovery.registry import register_installation
    from agentforge.discovery.service import AgentDiscoveryService
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    found = AgentDiscoveryService().discover()
    items = []
    if persist:
        engine = create_database_engine(settings)
        if engine is None:
            typer.echo("Database is not configured", err=True)
            raise typer.Exit(DEPENDENCY_UNAVAILABLE)
        with unit_of_work_connection(engine) as uow:
            for row in found:
                inst = register_installation(uow.session, row)
                payload = row.to_dict()
                payload["installationId"] = inst.installation_id
                items.append(payload)
    else:
        items = [row.to_dict() for row in found]
    emit(
        {"items": items, "count": len(items)},
        as_json=json_out,
        human=f"discovered={len(items)} (discovery≠schedulable)",
    )


@agent_app.command("profile")
def agent_profile(
    installation_id: str = typer.Option(..., "--installation-id"),
    adapter_id: str = typer.Option(..., "--adapter-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Create profile + capability matrix for an installation (honest unknown/unsupported)."""
    from agentforge.discovery.registry import DiscoveryRegistryError, create_profile
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            profile, check = create_profile(
                uow.session, installation_id=installation_id, adapter_id=adapter_id
            )
            payload = {
                "profile": profile.model_dump(mode="json", by_alias=True),
                "capabilityCheck": check.model_dump(mode="json", by_alias=True),
                "accessLevel": profile.access_level,
            }
    except DiscoveryRegistryError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"profile={profile.profile_id} accessLevel={profile.access_level}",
    )


@approval_app.command("list")
def approval_list(
    status: str | None = typer.Option(None, "--status"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List action-authorization ledger rows."""
    from agentforge.permissions.service import list_approvals
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    with unit_of_work_connection(engine) as uow:
        items = list_approvals(uow.session, status=status)
        payload = {
            "items": [i.model_dump(mode="json", by_alias=True) for i in items],
            "count": len(items),
        }
    emit(payload, as_json=json_out, human=f"approvals={len(items)}")


@approval_app.command("decide")
def approval_decide(
    approval_id: str = typer.Option(..., "--id"),
    decision: str = typer.Option(..., "--decision", help="approve|reject"),
    action_digest: str = typer.Option(..., "--action-digest"),
    note: str | None = typer.Option(None, "--note"),
    forward: bool = typer.Option(True, "--forward/--no-forward"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Record user decision; optionally forward to native adapter."""
    from agentforge.permissions.service import ApprovalError, decide
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    if decision not in {"approve", "reject"}:
        typer.echo("decision must be approve or reject", err=True)
        raise typer.Exit(FAILURE)
    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            summary = decide(
                uow.session,
                approval_id=approval_id,
                decision=decision,  # type: ignore[arg-type]
                action_digest=action_digest,
                note=note,
                forward=forward,
            )
            payload = summary.model_dump(mode="json", by_alias=True)
    except ApprovalError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=(
            f"approval={summary.id} status={summary.status} "
            f"nativeConfirmed={summary.native_confirmed}"
        ),
    )


@approval_app.command("get")
def approval_get(
    approval_id: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show one approval ledger row."""
    from agentforge.permissions.service import ApprovalError, get_approval
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        with unit_of_work_connection(engine) as uow:
            summary = get_approval(uow.session, approval_id)
            payload = summary.model_dump(mode="json", by_alias=True)
    except ApprovalError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"approval={summary.id} status={summary.status}",
    )


@runner_app.command("profiles")
def runner_profiles(json_out: bool = typer.Option(False, "--json")) -> None:
    """List registered Runner profiles (no arbitrary shell entry)."""
    from agentforge.runner.profiles import list_profiles

    items = [
        {
            "profileId": p.profile_id,
            "hostSupported": p.host_supported,
            "dockerRequired": p.docker_required,
            "description": p.description,
        }
        for p in list_profiles()
    ]
    emit({"items": items}, as_json=json_out, human=f"profiles={len(items)}")


@runner_app.command("issue")
def runner_issue(
    profile_id: str = typer.Option(..., "--profile-id"),
    workspace_id: str = typer.Option(..., "--workspace-id"),
    workspace_root: str = typer.Option(..., "--workspace-root"),
    scope: str = typer.Option(..., "--scope"),
    params_json: str = typer.Option("{}", "--params-json"),
    expires_hours: int = typer.Option(1, "--expires-hours"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Issue a Runner ticket (does not execute)."""
    from datetime import UTC, datetime, timedelta

    from agentforge.contracts.runner import RunnerTicketIssueRequest
    from agentforge.runner.service import RunnerError, RunnerService
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        params = json.loads(params_json)
        body = RunnerTicketIssueRequest.model_validate(
            {
                "profileId": profile_id,
                "workspaceId": workspace_id,
                "workspaceRoot": workspace_root,
                "scope": scope,
                "params": params,
                "expiresAt": datetime.now(UTC) + timedelta(hours=expires_hours),
            }
        )
        with unit_of_work_connection(engine) as uow:
            ticket = RunnerService(uow.session).issue(body)
            payload = ticket.model_dump(mode="json", by_alias=True)
    except (RunnerError, json.JSONDecodeError, Exception) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"operation={ticket.operation_id} digest={ticket.action_digest[:12]}…",
    )


@runner_app.command("execute")
def runner_execute(
    operation_id: str = typer.Option(..., "--operation-id"),
    action_digest: str = typer.Option(..., "--action-digest"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Execute a previously issued Runner ticket."""
    from agentforge.contracts.runner import RunnerExecuteRequest
    from agentforge.runner.executor import execute_runner
    from agentforge.runner.service import RunnerError
    from agentforge.storage.database import create_database_engine

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    try:
        ticket = execute_runner(
            engine,
            RunnerExecuteRequest.model_validate(
                {
                    "operationId": operation_id,
                    "actionDigest": action_digest,
                }
            ),
        )
        payload = ticket.model_dump(mode="json", by_alias=True)
    except RunnerError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"operation={ticket.operation_id} status={ticket.status}",
    )


@artifact_app.command("consume-check")
def artifact_consume_check(
    artifact_id: str = typer.Option(..., "--artifact-id"),
    version: int = typer.Option(..., "--version"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Check whether a publication may be used as downstream input (D10 gate required)."""
    from pathlib import Path

    from agentforge.artifacts.service import ArtifactService
    from agentforge.artifacts.store import ArtifactStore
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    with unit_of_work_connection(engine) as uow:
        store = ArtifactStore(Path(settings.state_dir) / "artifact_store")
        result = ArtifactService(uow.session, store).can_consume(artifact_id, version)
        payload = result.model_dump(mode="json", by_alias=True)
    emit(
        payload,
        as_json=json_out,
        human=f"allowed={result.allowed} reason={result.reason}",
    )


@document_app.command("check-markdown")
def document_check_markdown(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    section: Annotated[list[str] | None, typer.Option("--section", help="Required heading")] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Run markdown_structure@1 against a local file (offline helper; not a gate proof)."""
    from agentforge.contracts.documents import MarkdownStructureConfig
    from agentforge.document_artifacts.markdown_checks import check_markdown_structure_config

    data = path.read_bytes()
    required = section if section else ["概述"]
    config = MarkdownStructureConfig.model_validate(
        {
            "schemaVersion": "1",
            "requiredSections": required,
            "allowRawHtml": False,
        }
    )
    outcome = check_markdown_structure_config(data, config, source_path=path.name)
    payload = outcome.model_dump(mode="json", by_alias=True)
    emit(payload, as_json=json_out, human=f"status={outcome.status} message={outcome.message}")
    if outcome.status != "passed":
        raise typer.Exit(FAILURE)


@document_app.command("check-pptx")
def document_check_pptx(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Run pptx_package@1 and pptx_content@1 against a local PPTX file."""
    from agentforge.contracts.documents import PptxContentConfig, PptxPackageConfig
    from agentforge.document_artifacts.pptx_checks import check_pptx_content, check_pptx_package

    data = path.read_bytes()
    package = check_pptx_package(data, PptxPackageConfig())
    content = check_pptx_content(data, PptxContentConfig())
    payload = {
        "package": package.model_dump(mode="json", by_alias=True),
        "content": content.model_dump(mode="json", by_alias=True),
    }
    emit(
        payload,
        as_json=json_out,
        human=f"package={package.status} content={content.status}",
    )
    if package.status != "passed" or content.status != "passed":
        raise typer.Exit(FAILURE)


@document_app.command("renderer-status")
def document_renderer_status(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show host LibreOffice/Poppler availability for PPTX render."""
    from agentforge.document_artifacts.render_profiles import profile_status

    payload = profile_status()
    emit(payload, as_json=json_out, human=f"status={payload.get('status')}")


@retrieval_app.command("check-scope")
def retrieval_check_scope(
    path: Annotated[list[str], typer.Option("--path", help="Relative path to test")],
    scope: Annotated[
        list[str],
        typer.Option("--scope", help="file:path or dir:path/ grant"),
    ],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Offline EffectiveReadScope path check (component match; not a live grant)."""
    from agentforge.contracts.retrieval import ReadScopeSpec
    from agentforge.retrieval.actors import resolve_actor
    from agentforge.retrieval.scopes import path_in_scopes, resolve_effective_read_scope

    specs: list[ReadScopeSpec] = []
    for raw in scope:
        if raw.startswith("dir:"):
            specs.append(ReadScopeSpec(kind="directory", path=raw[4:]))
        elif raw.startswith("file:"):
            specs.append(ReadScopeSpec(kind="file", path=raw[5:]))
        else:
            # Legacy: exact file only
            specs.append(ReadScopeSpec(kind="file", path=raw))
    actor = resolve_actor(actor_kind="user", principal_id="cli_local", project_id="prj_cli")
    effective = resolve_effective_read_scope(actor=actor, work_package_scopes=specs)
    rows = [{"path": p, "allowed": path_in_scopes(p, effective.scopes)} for p in path]
    payload = {"scopeHash": effective.scope_hash, "results": rows}
    allowed_n = sum(1 for r in rows if r["allowed"])
    emit(payload, as_json=json_out, human=f"allowed={allowed_n}/{len(rows)}")


@retrieval_app.command("exclude-check")
def retrieval_exclude_check(
    path: Annotated[str, typer.Argument(help="Relative path")],
    file: Annotated[
        Path | None,
        typer.Option("--file", exists=True, dir_okay=False, readable=True),
    ] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Classify path/content under secret-policy-v1 (offline; does not print secret matches)."""
    from agentforge.retrieval.exclude import classify_file

    content = file.read_bytes() if file is not None else None
    decision = classify_file(path, size=len(content) if content else None, content=content)
    payload = {
        "path": path,
        "excluded": decision.excluded,
        "reasonCode": decision.reason_code,
        "secretPolicyVersion": decision.secret_policy_version,
    }
    emit(
        payload,
        as_json=json_out,
        human=f"excluded={decision.excluded} reason={decision.reason_code}",
    )


@retrieval_app.command("symbols")
def retrieval_symbols(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Extract Python AST symbols from a local file (offline helper)."""
    from agentforge.retrieval.symbols import extract_symbols_for_path

    raw = path.read_bytes()
    result = extract_symbols_for_path(path.name, raw)
    payload = {
        "language": result.language,
        "parseStatus": result.parse_status,
        "quality": result.quality,
        "reasonCode": result.reason_code,
        "symbols": [
            {
                "key": s.symbol_key,
                "name": s.name,
                "kind": s.kind,
                "startLine": s.start_line,
                "endLine": s.end_line,
            }
            for s in result.symbols
        ],
    }
    emit(
        payload,
        as_json=json_out,
        human=f"status={result.parse_status} symbols={len(result.symbols)}",
    )


@retrieval_app.command("search-paths")
def retrieval_search_paths(
    query: Annotated[str, typer.Option("--query")],
    path: Annotated[list[str], typer.Option("--path", help="Manifest relative path")],
    scope: Annotated[list[str], typer.Option("--scope", help="file: or dir: grant")],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Authorized path search over an explicit path list (no host walk)."""
    import hashlib

    from agentforge.contracts.retrieval import ReadScopeSpec, SourceFileEntry
    from agentforge.retrieval.actors import resolve_actor
    from agentforge.retrieval.audit import build_query_audit, redact_for_log
    from agentforge.retrieval.queries import search_paths
    from agentforge.retrieval.scopes import resolve_effective_read_scope

    specs: list[ReadScopeSpec] = []
    for raw in scope:
        if raw.startswith("dir:"):
            specs.append(ReadScopeSpec(kind="directory", path=raw[4:]))
        elif raw.startswith("file:"):
            specs.append(ReadScopeSpec(kind="file", path=raw[5:]))
        else:
            specs.append(ReadScopeSpec(kind="file", path=raw))
    actor = resolve_actor(actor_kind="user", principal_id="cli_local", project_id="prj_cli")
    effective = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=specs,
        allowed_source_snapshot_ids=["rss_cli"],
    )
    files = [
        SourceFileEntry(
            file_id=f"file_{hashlib.sha256(p.encode()).hexdigest()[:16]}",
            relative_path=p,
            content_hash=hashlib.sha256(p.encode()).hexdigest(),
            size=0,
            media_type="application/octet-stream",
        )
        for p in path
    ]
    result = search_paths(scope=effective, files=files, query=query)
    audit = build_query_audit(
        operation="search_paths",
        actor_kind=actor.actor_kind,
        principal_id=actor.principal_id,
        project_id=actor.project_id,
        source_snapshot_id="rss_cli",
        mode="path",
        query=query,
        result_code="ok",
        authorized_hit_count=result.authorized_hit_count,
    )
    payload = {
        "result": result.model_dump(mode="json", by_alias=True),
        "audit": redact_for_log(audit.as_dict()),
    }
    emit(
        payload,
        as_json=json_out,
        human=f"hits={result.authorized_hit_count}",
    )


def _git_service() -> tuple[Any, Any, Any, Any, Any]:
    from pathlib import Path

    from agentforge.artifacts.store import ArtifactStore
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    store = ArtifactStore(Path(settings.state_dir) / "artifact_store")
    state_dir = Path(settings.state_dir)
    return settings, engine, store, state_dir, unit_of_work_connection


def _template_api_headers(settings: Settings) -> dict[str, str]:
    token = read_token(settings)
    return {"Authorization": f"Bearer {token}"}


@template_app.command("list")
def template_list(json_out: bool = typer.Option(False, "--json")) -> None:
    """List collaboration template summaries via HTTP."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.get("/api/v1/templates", headers=_template_api_headers(settings))
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(payload, as_json=json_out, human=f"templates={len(payload.get('items') or [])}")


@template_app.command("inspect")
def template_inspect(
    file: Annotated[Path, typer.Option("--file", exists=True, dir_okay=False)],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Parse a local YAML file with the secure codec (no import, no run)."""
    from agentforge.contracts.templates import TemplateDocumentV3
    from agentforge.templates.contracts import detect_template_version
    from agentforge.templates.hashing import compute_template_content_hash
    from agentforge.templates.yaml_codec import load_strict_document

    raw = file.read_bytes()
    mapping = load_strict_document(raw)
    version = detect_template_version(mapping)
    payload: dict[str, Any] = {"schemaVersion": version, "path": str(file)}
    if version == "3" and mapping.get("kind") != "template_migration_proposal_v1":
        doc = TemplateDocumentV3.model_validate(mapping)
        payload["contentHash"] = compute_template_content_hash(doc)
        payload["name"] = doc.name
    emit(payload, as_json=json_out, human=f"schemaVersion={version}")


@template_app.command("import")
def template_import(
    file: Annotated[Path, typer.Option("--file", exists=True, dir_okay=False)],
    json_out: bool = typer.Option(False, "--json"),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key"),
) -> None:
    """Import a portable v3 YAML template via HTTP."""
    settings = load_settings()
    body = {"yamlText": file.read_text(encoding="utf-8"), "displaySourceName": file.name}
    headers = _template_api_headers(settings)
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        with httpx.Client(base_url=settings.base_url, timeout=60, trust_env=False) as client:
            response = client.post("/api/v1/templates/imports", headers=headers, json=body)
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"template={payload.get('templateId')} version={payload.get('versionNo')}",
    )


@template_app.command("migrate")
def template_migrate(
    file: Annotated[Path, typer.Option("--file", exists=True, dir_okay=False)],
    proposal_out: Annotated[Path | None, typer.Option("--proposal-out")] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Preview v1/v2 → v3 migration advice (not an executable import)."""
    settings = load_settings()
    body = {"yamlText": file.read_text(encoding="utf-8")}
    try:
        with httpx.Client(base_url=settings.base_url, timeout=60, trust_env=False) as client:
            response = client.post(
                "/api/v1/templates/migration-previews",
                headers=_template_api_headers(settings),
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    if proposal_out is not None:
        if proposal_out.exists():
            typer.echo("Refusing to overwrite existing proposal file", err=True)
            raise typer.Exit(FAILURE)
        proposal_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    gaps = len(payload.get("gaps") or [])
    emit(payload, as_json=json_out, human=f"migration gaps={gaps}")


@template_app.command("preview")
def template_preview(
    run_id: Annotated[str, typer.Option("--run")],
    template_version: Annotated[str, typer.Option("--template-version")],
    parameters_file: Annotated[Path | None, typer.Option("--parameters-file", exists=True)] = None,
    expected_status_version: int = typer.Option(1, "--expected-status-version"),
    expected_plan_version: int | None = typer.Option(None, "--expected-plan-version"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Create a persisted template instantiate preview for a run."""
    settings = load_settings()
    parameters: dict[str, Any] = {}
    if parameters_file is not None:
        parameters = json.loads(parameters_file.read_text(encoding="utf-8"))
    body = {
        "templateVersionId": template_version,
        "parameters": parameters,
        "inputBindings": {},
        "expectedStatusVersion": expected_status_version,
        "expectedPlanVersion": expected_plan_version,
    }
    try:
        with httpx.Client(base_url=settings.base_url, timeout=60, trust_env=False) as client:
            response = client.post(
                f"/api/v1/runs/{run_id}/template-previews",
                headers=_template_api_headers(settings),
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=(
            f"preview={payload.get('previewId')} status={payload.get('compilationStatus')} "
            f"hash={payload.get('previewHash')}"
        ),
    )


@template_app.command("apply")
def template_apply(
    preview_id: Annotated[str, typer.Option("--preview")],
    expected_hash: Annotated[str, typer.Option("--expected-hash")],
    expected_status_version: int = typer.Option(..., "--expected-status-version"),
    expected_plan_version: int | None = typer.Option(None, "--expected-plan-version"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Apply a valid preview as a proposed plan (still requires assign + confirm)."""
    settings = load_settings()
    body = {
        "expectedPreviewHash": expected_hash,
        "expectedStatusVersion": expected_status_version,
        "expectedPlanVersion": expected_plan_version,
    }
    headers = _template_api_headers(settings)
    headers["Idempotency-Key"] = idempotency_key
    try:
        with httpx.Client(base_url=settings.base_url, timeout=60, trust_env=False) as client:
            response = client.post(
                f"/api/v1/template-previews/{preview_id}/apply",
                headers=headers,
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=(
            f"applied planVersion={payload.get('planVersion')} next={payload.get('nextAction')}"
        ),
    )


def _tools_api_headers(settings: Settings) -> dict[str, str]:
    token = read_token(settings)
    return {"Authorization": f"Bearer {token}"}


@tools_app.command("server-register")
def tools_server_register(
    config: Annotated[Path, typer.Option("--config", exists=True, dir_okay=False)],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Register a draft MCP server config (no network)."""
    settings = load_settings()
    body = json.loads(config.read_text(encoding="utf-8"))
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.post(
                "/api/v1/tool-servers",
                headers=_tools_api_headers(settings),
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"server={payload.get('serverId')} status={payload.get('status')}",
    )


@tools_app.command("server-probe")
def tools_server_probe(
    server: Annotated[str, typer.Option("--server")],
    expected_config_version: Annotated[int, typer.Option("--expected-config-version")] = 1,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Enqueue a real probe operation (202 + operationId)."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.post(
                f"/api/v1/tool-servers/{server}/probes",
                headers=_tools_api_headers(settings),
                params={"expected_config_version": expected_config_version},
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"operation={payload.get('operationId')} status={payload.get('status')}",
    )


@tools_app.command("catalog-show")
def tools_catalog_show(
    server: Annotated[str, typer.Option("--server")],
    snapshot: Annotated[str, typer.Option("--snapshot")],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show a fixed catalog snapshot."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.get(
                f"/api/v1/tool-servers/{server}/catalogs/{snapshot}",
                headers=_tools_api_headers(settings),
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    tools = payload.get("tools") or []
    emit(payload, as_json=json_out, human=f"tools={len(tools)} hash={payload.get('catalogHash')}")


@tools_app.command("call-prepare")
def tools_call_prepare(
    run: Annotated[str, typer.Option("--run")],
    tool_binding: Annotated[str, typer.Option("--tool-binding")],
    arguments_file: Annotated[Path, typer.Option("--arguments-file", exists=True, dir_okay=False)],
    expected_plan_version: Annotated[int, typer.Option("--expected-plan-version")] = 1,
    expected_assignment_version: Annotated[int, typer.Option("--expected-assignment-version")] = 1,
    expected_status_version: Annotated[int, typer.Option("--expected-status-version")] = 0,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Prepare a concrete tool call (no external I/O)."""
    settings = load_settings()
    arguments = json.loads(arguments_file.read_text(encoding="utf-8"))
    body = {
        "runId": run,
        "toolBindingId": tool_binding,
        "arguments": arguments,
        "expectedPlanVersion": expected_plan_version,
        "expectedAssignmentVersion": expected_assignment_version,
        "expectedStatusVersion": expected_status_version,
    }
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.post(
                "/api/v1/tool-calls/prepare",
                headers=_tools_api_headers(settings),
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"operation={payload.get('operationId')} digest={payload.get('actionDigest')}",
    )


@tools_app.command("call-decide")
def tools_call_decide(
    operation: Annotated[str, typer.Option("--operation")],
    expected_digest: Annotated[str, typer.Option("--expected-digest")],
    expected_status_version: Annotated[int, typer.Option("--expected-status-version")] = 1,
    approve: bool = typer.Option(False, "--approve"),
    reject: bool = typer.Option(False, "--reject"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Approve or reject a prepared tool operation."""
    if approve == reject:
        typer.echo("Specify exactly one of --approve or --reject", err=True)
        raise typer.Exit(FAILURE)
    settings = load_settings()
    body = {
        "decision": "approve" if approve else "reject",
        "expectedActionDigest": expected_digest,
        "expectedStatusVersion": expected_status_version,
    }
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.post(
                f"/api/v1/tool-operations/{operation}/decisions",
                headers=_tools_api_headers(settings),
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"operation={payload.get('operationId')} status={payload.get('status')}",
    )


@tools_app.command("call-status")
def tools_call_status(
    operation: Annotated[str, typer.Option("--operation")],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show tool operation status."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.get(
                f"/api/v1/tool-operations/{operation}",
                headers=_tools_api_headers(settings),
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"status={payload.get('status')} result={payload.get('resultAvailable')}",
    )


@tools_app.command("call-cancel")
def tools_call_cancel(
    operation: Annotated[str, typer.Option("--operation")],
    reason: Annotated[str, typer.Option("--reason")] = "user request",
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Request cancel; does not claim remote side effects were rolled back."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.post(
                f"/api/v1/tool-operations/{operation}/cancel",
                headers=_tools_api_headers(settings),
                json={"reason": reason},
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    emit(
        payload,
        as_json=json_out,
        human=f"status={payload.get('status')} disposition={payload.get('disposition')}",
    )


@tools_app.command("capabilities")
def tools_capabilities(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show honest MCP transport/auth support matrix."""
    settings = load_settings()
    try:
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            response = client.get(
                "/api/v1/tool-capabilities",
                headers=_tools_api_headers(settings),
            )
            response.raise_for_status()
            payload = response.json()
    except CredentialError:
        raise typer.Exit(AUTH_FAILURE) from None
    except httpx.HTTPError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc
    stdio = (payload.get("stdio") or {}).get("status")
    emit(payload, as_json=json_out, human=f"http=supported stdio={stdio}")


@git_app.command("prepare")
def git_prepare(
    project_id: str = typer.Option(..., "--project-id"),
    baseline_id: str = typer.Option(..., "--baseline-id"),
    source_root: str = typer.Option(..., "--source-root"),
    directory_identity: str = typer.Option(..., "--directory-identity"),
    strategy: str = typer.Option("commit_only", "--strategy"),
    dirty_snapshot_id: str | None = typer.Option(None, "--dirty-snapshot-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Prepare a platform worktree bound to a confirmed baseline."""
    from agentforge.contracts.git_workspaces import PrepareWorktreeRequest
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService

    _settings, engine, store, state_dir, uow_fn = _git_service()
    try:
        body = PrepareWorktreeRequest.model_validate(
            {
                "projectId": project_id,
                "baselineId": baseline_id,
                "strategy": strategy,
                "sourceRoot": source_root,
                "directoryIdentity": directory_identity,
                "dirtySnapshotId": dirty_snapshot_id,
            }
        )
        with uow_fn(engine) as uow:
            view = GitWorkspaceService(uow.session, store, state_dir).prepare_worktree(body)
            payload = view.model_dump(mode="json", by_alias=True)
    except GitWorkspaceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"workspace={view.workspace_id} status={view.status}",
    )


@git_app.command("capture-dirty")
def git_capture_dirty(
    project_id: str = typer.Option(..., "--project-id"),
    baseline_id: str = typer.Option(..., "--baseline-id"),
    source_root: str = typer.Option(..., "--source-root"),
    paths: str = typer.Option(..., "--paths", help="Comma-separated relative paths"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Explicitly capture selected dirty paths (no auto stash)."""
    from agentforge.contracts.git_workspaces import CaptureDirtySnapshotRequest
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService

    _settings, engine, store, state_dir, uow_fn = _git_service()
    try:
        body = CaptureDirtySnapshotRequest.model_validate(
            {
                "projectId": project_id,
                "baselineId": baseline_id,
                "sourceRoot": source_root,
                "selectedPaths": [p.strip() for p in paths.split(",") if p.strip()],
            }
        )
        with uow_fn(engine) as uow:
            view = GitWorkspaceService(uow.session, store, state_dir).capture_dirty(body)
            payload = view.model_dump(mode="json", by_alias=True)
    except GitWorkspaceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"snapshot={view.snapshot_id} paths={view.path_count}",
    )


@git_app.command("freeze-snapshot")
def git_freeze_snapshot(
    workspace_id: str = typer.Option(..., "--workspace-id"),
    stop_evidence_json: str = typer.Option(
        ...,
        "--stop-evidence-json",
        help="GitStopEvidence JSON (operationId, attemptId, generation, evidenceSha256, ...)",
    ),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Freeze a recoverable workspace snapshot into the D06 store."""
    from agentforge.contracts.git_workspaces import FreezeWorkspaceSnapshotRequest
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService

    _settings, engine, store, state_dir, uow_fn = _git_service()
    try:
        evidence = json.loads(stop_evidence_json)
        with uow_fn(engine) as uow:
            view = GitWorkspaceService(uow.session, store, state_dir).freeze_snapshot(
                FreezeWorkspaceSnapshotRequest.model_validate(
                    {"workspaceId": workspace_id, "stopEvidence": evidence}
                )
            )
            payload = view.model_dump(mode="json", by_alias=True)
    except (GitWorkspaceError, json.JSONDecodeError) as exc:
        typer.echo(
            str(exc) if not isinstance(exc, GitWorkspaceError) else f"{exc.code}: {exc.message}",
            err=True,
        )
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"snapshot={view.snapshot_id} hash={view.content_hash[:12]}…",
    )


@git_app.command("integrate")
def git_integrate(
    project_id: str = typer.Option(..., "--project-id"),
    baseline_id: str = typer.Option(..., "--baseline-id"),
    source_root: str = typer.Option(..., "--source-root"),
    directory_identity: str = typer.Option(..., "--directory-identity"),
    workspace_ids: str = typer.Option(..., "--workspace-ids", help="Comma-separated ids"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Merge candidate workspace snapshots; conflicts stay explicit (not stage-released)."""
    from agentforge.contracts.git_workspaces import IntegrateRequest
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService

    _settings, engine, store, state_dir, uow_fn = _git_service()
    # Format: workspaceId:snapshotId[,...]
    snapshot_pairs = [x.strip() for x in workspace_ids.split(",") if x.strip()]
    refs = []
    for item in snapshot_pairs:
        if ":" not in item:
            typer.echo("Use --workspace-ids workspaceId:snapshotId,...", err=True)
            raise typer.Exit(CONFIG_ERROR)
        wid, sid = item.split(":", 1)
        refs.append({"workspaceId": wid, "snapshotId": sid})
    try:
        body = IntegrateRequest.model_validate(
            {
                "projectId": project_id,
                "baselineId": baseline_id,
                "sourceRoot": source_root,
                "directoryIdentity": directory_identity,
                "candidateSnapshots": refs,
            }
        )
        with uow_fn(engine) as uow:
            view = GitWorkspaceService(uow.session, store, state_dir).integrate(body)
            payload = view.model_dump(mode="json", by_alias=True)
    except GitWorkspaceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=(
            f"integration={view.integration_id} status={view.status} "
            f"stageReleased={view.stage_released}"
        ),
    )


@git_app.command("cleanup")
def git_cleanup(
    workspace_id: str = typer.Option(..., "--workspace-id"),
    force: bool = typer.Option(False, "--force"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Remove a platform worktree; never deletes the user source root."""
    from agentforge.contracts.git_workspaces import CleanupWorktreeRequest
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService

    _settings, engine, store, state_dir, uow_fn = _git_service()
    try:
        with uow_fn(engine) as uow:
            view = GitWorkspaceService(uow.session, store, state_dir).cleanup(
                CleanupWorktreeRequest.model_validate({"workspaceId": workspace_id, "force": force})
            )
            payload = view.model_dump(mode="json", by_alias=True)
    except GitWorkspaceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"workspace={view.workspace_id} status={view.status}",
    )


def _run_service() -> tuple[Any, Any, Any]:
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("database_unavailable: Database is not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    return settings, engine, unit_of_work_connection


@run_app.command("create")
def run_create(
    project_id: str = typer.Option(..., "--project-id"),
    goal: str = typer.Option(..., "--goal"),
    outputs: str = typer.Option("markdown", "--outputs", help="Comma-separated artifact kinds"),
    mode: str = typer.Option("auto", "--mode", help="auto|single|team"),
    execution_profile: str = typer.Option(
        "container",
        "--execution-profile",
        help="container|host_authorized (host_authorized required for host pytest checks)",
    ),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Create a run goal. Does not start development agents."""
    from agentforge.contracts.runs import RunCreateRequest
    from agentforge.planning.service import PlanningError, PlanningService

    _settings, engine, uow_fn = _run_service()
    kinds = [k.strip() for k in outputs.split(",") if k.strip()]
    if mode not in {"auto", "single", "team"}:
        typer.echo("Invalid --mode; use auto, single, or team", err=True)
        raise typer.Exit(CONFIG_ERROR)
    if execution_profile not in {"container", "host_authorized"}:
        typer.echo("Invalid --execution-profile; use container or host_authorized", err=True)
        raise typer.Exit(CONFIG_ERROR)
    try:
        with uow_fn(engine) as uow:
            view = PlanningService(uow.session).create_run(
                RunCreateRequest.model_validate(
                    {
                        "projectId": project_id,
                        "goal": goal,
                        "mode": mode,
                        "outputs": kinds,
                        "executionProfile": execution_profile,
                        "budget": {},
                        "idempotencyKey": idempotency_key,
                    }
                )
            )
            payload = view.model_dump(mode="json", by_alias=True)
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"run={view.run_id} status={view.status}")


@run_app.command("get")
def run_get(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.planning.service import PlanningError, PlanningService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = PlanningService(uow.session).get_run(run_id)
            payload = view.model_dump(mode="json", by_alias=True)
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"run={view.id} status={view.status}")


@run_app.command("integrate")
def run_integrate(
    run_id: str = typer.Option(..., "--run-id"),
    selection_id: str = typer.Option(..., "--selection-id"),
    selection_hash: str = typer.Option(..., "--selection-hash"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Request + process an integration build from a fixed selection. Not acceptance."""
    from agentforge.contracts.integrations import IntegrationBuildRequest
    from agentforge.integration.coordinator import (
        IntegrationError,
        process_integration_build,
        request_integration_build,
    )
    from agentforge.queries.authorization import api_principal

    settings, engine, _uow_fn = _run_service()
    try:
        accepted = request_integration_build(
            engine,
            principal=api_principal(),
            run_id=run_id,
            body=IntegrationBuildRequest.model_validate(
                {
                    "selectionId": selection_id,
                    "selectionHash": selection_hash,
                    "idempotencyKey": idempotency_key,
                }
            ),
            settings=settings,
        )
        view = process_integration_build(engine, settings, build_id=accepted.build_id)
        payload = view.model_dump(mode="json", by_alias=True)
    except IntegrationError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"build={view.build_id} status={view.status} version={view.result_version_id}",
    )


@run_app.command("select-integration")
def run_select_integration(
    run_id: str = typer.Option(..., "--run-id"),
    handoff_ref: str = typer.Option(..., "--handoff-ref"),
    handoff_hash: str = typer.Option(..., "--handoff-hash"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    merge_policy_ref: str | None = typer.Option(None, "--merge-policy-ref"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Fix released handoff inputs into an immutable selection. Does not build."""
    from agentforge.contracts.integrations import IntegrationSelectionRequest
    from agentforge.integration.selection import SelectionError, create_selection
    from agentforge.queries.authorization import api_principal

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = create_selection(
                uow.session,
                principal=api_principal(),
                run_id=run_id,
                request=IntegrationSelectionRequest.model_validate(
                    {
                        "handoffRef": handoff_ref,
                        "handoffHash": handoff_hash,
                        "idempotencyKey": idempotency_key,
                        "mergePolicyRef": merge_policy_ref,
                    }
                ),
            )
            payload = view.model_dump(mode="json", by_alias=True)
    except SelectionError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"selection={view.selection_id} hash={view.selection_hash[:12]}…",
    )


@run_app.command("delivery")
def run_delivery(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show current delivery pointer (technical vs acceptance status)."""
    from agentforge.delivery.acceptance import get_delivery_pointer

    _settings, engine, uow_fn = _run_service()
    with uow_fn(engine) as uow:
        view = get_delivery_pointer(uow.session, run_id=run_id)
        payload = view.model_dump(mode="json", by_alias=True)
    human = (
        f"delivery revision={view.delivery_revision} "
        f"technical={view.technical_status} acceptance={view.acceptance_status}"
    )
    emit(payload, as_json=json_out, human=human)


@run_app.command("accept")
def run_accept(
    run_id: str = typer.Option(..., "--run-id"),
    version_id: str = typer.Option(..., "--version-id"),
    manifest_hash: str = typer.Option(..., "--manifest-hash"),
    delivery_revision: int = typer.Option(..., "--delivery-revision"),
    expected_status_version: int = typer.Option(..., "--expected-status-version"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    decision: str = typer.Option("accept", "--decision"),
    member_id: Annotated[list[str] | None, typer.Option("--member-id")] = None,
    rejected_member_id: Annotated[list[str] | None, typer.Option("--rejected-member-id")] = None,
    manifest_revision: int = typer.Option(1, "--manifest-revision"),
    note: str | None = typer.Option(None, "--note"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Record user acceptance of a fixed manifest. Does not push or deploy."""
    from agentforge.artifacts.store import ArtifactStore
    from agentforge.contracts.delivery import AcceptanceDecisionRequest
    from agentforge.delivery.acceptance import AcceptanceError, decide_acceptance
    from agentforge.queries.authorization import api_principal

    settings, engine, _uow_fn = _run_service()
    accepted_ids = list(member_id or [])
    rejected_ids = list(rejected_member_id or [])
    try:
        body = AcceptanceDecisionRequest.model_validate(
            {
                "integrationVersion": version_id,
                "manifestHash": manifest_hash,
                "manifestRevision": manifest_revision,
                "expectedStatusVersion": expected_status_version,
                "decision": decision,
                "acceptedMemberIds": accepted_ids,
                "rejectedMemberIds": rejected_ids,
                "note": note,
            }
        )
        result = decide_acceptance(
            engine,
            ArtifactStore(settings.state_dir / "artifact_store"),
            principal=api_principal(),
            run_id=run_id,
            expected_delivery_revision=delivery_revision,
            idempotency_key=idempotency_key,
            body=body,
        )
        payload = result.model_dump(mode="json", by_alias=True)
    except AcceptanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    except Exception as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=(
            f"decision={result.decision} acceptance={result.acceptance_status} "
            f"technical={result.technical_status} current={result.is_current} "
            f"run={result.run_status}"
        ),
    )


@run_app.command("events")
def run_events(
    run_id: str = typer.Option(..., "--run-id"),
    follow: bool = typer.Option(False, "--follow"),
    after_sequence: int | None = typer.Option(None, "--after-sequence"),
    cursor_file: Annotated[Path | None, typer.Option("--cursor-file")] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Stream run events via SSE. Does not start the Run. Bearer never written to cursor file."""
    from agentforge.streaming.client import (
        ClientRunProjection,
        apply_public_event,
        load_cursor_file,
        parse_sse_stream,
        save_cursor_file,
    )

    settings = load_settings()
    try:
        token = read_token(settings)
    except CredentialError:
        typer.echo("Authentication required", err=True)
        raise typer.Exit(AUTH_FAILURE) from None

    projection = ClientRunProjection(run_id=run_id)
    if cursor_file is not None and cursor_file.exists():
        try:
            projection = load_cursor_file(cursor_file, run_id=run_id)
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(FAILURE) from None
    elif after_sequence is not None:
        projection.applied_sequence = after_sequence
    else:
        # Bootstrap from snapshot latestSequence when no cursor provided
        with httpx.Client(base_url=settings.base_url, timeout=30, trust_env=False) as client:
            snap = client.get(
                f"/api/v1/runs/{run_id}/snapshot",
                headers={"Authorization": f"Bearer {token}"},
            )
            if snap.status_code >= 400:
                typer.echo(f"snapshot_failed: {snap.status_code} {snap.text}", err=True)
                raise typer.Exit(FAILURE)
            body = snap.json()
            projection.applied_sequence = int(body.get("latestSequence") or 0)

    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
    if projection.last_applied_event_id:
        headers["Last-Event-ID"] = projection.last_applied_event_id
    params = {"afterSequence": projection.applied_sequence}

    timeout = httpx.Timeout(None if follow else 60.0, connect=10.0)
    try:
        with httpx.Client(base_url=settings.base_url, timeout=timeout, trust_env=False) as client:
            with client.stream(
                "GET",
                f"/api/v1/runs/{run_id}/events",
                headers=headers,
                params=params,
            ) as response:
                if response.status_code >= 400:
                    text = response.read().decode("utf-8", errors="replace")
                    typer.echo(f"{response.status_code}: {text}", err=True)
                    raise typer.Exit(FAILURE if response.status_code != 401 else AUTH_FAILURE)
                for parsed in parse_sse_stream(response.iter_bytes()):
                    if parsed.comment:
                        continue
                    if parsed.event in {
                        "resync_required",
                        "auth_revoked",
                        "server_draining",
                        "stream_limit_reached",
                        "snapshot_required",
                    }:
                        emit(
                            {"control": parsed.event, "data": parsed.data},
                            as_json=True,
                        )
                        if not follow:
                            break
                        continue
                    try:
                        payload = json.loads(parsed.data) if parsed.data else {}
                    except json.JSONDecodeError:
                        continue
                    try:
                        applied = apply_public_event(projection, payload)
                    except ValueError as exc:
                        typer.echo(str(exc), err=True)
                        raise typer.Exit(FAILURE) from None
                    if not applied:
                        continue
                    if cursor_file is not None:
                        save_cursor_file(cursor_file, projection)
                    if json_out:
                        emit(payload, as_json=True)
                    else:
                        typer.echo(
                            f"{payload.get('sequence')} {payload.get('type')} {payload.get('eventId')}"
                        )
                    if not follow:
                        # One-shot: drain remaining in first response batch then exit after idle?
                        # Without follow, still consume until server closes or control frame.
                        pass
    except httpx.HTTPError as exc:
        typer.echo(f"stream_error: {exc}", err=True)
        raise typer.Exit(FAILURE) from None


@run_app.command("propose")
def run_propose(
    run_id: str = typer.Option(..., "--run-id"),
    source: str = typer.Option("rules", "--source", help="rules|model|auto"),
    include_input_content: bool = typer.Option(False, "--include-input-content"),
    max_input_bytes: int = typer.Option(65536, "--max-input-bytes", min=1, max=131072),
    grant_id: str | None = typer.Option(None, "--grant-id"),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Generate a plan proposal and compile it. Does not approve."""
    from agentforge.contracts.plans import PlanProposalRequest
    from agentforge.planning.service import PlanningError

    _settings, engine, uow_fn = _run_service()
    try:
        from agentforge.planning.executor import propose_plan

        view = propose_plan(
            engine,
            _settings,
            run_id,
            PlanProposalRequest.model_validate(
                {
                    "source": source,
                    "grantId": grant_id,
                    "idempotencyKey": idempotency_key,
                    "includeInputContent": include_input_content,
                    "maxInputBytes": max_input_bytes,
                }
            ),
        )
        payload = view.model_dump(mode="json", by_alias=True)
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    compile_status = view.compilation.status if view.compilation else "?"
    emit(
        payload,
        as_json=json_out,
        human=f"plan v{view.plan_version} compile={compile_status} hash={view.plan_hash[:12]}…",
    )


@run_app.command("plan")
def run_plan(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.planning.service import PlanningError, PlanningService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = PlanningService(uow.session).get_plan(run_id)
            payload = view.model_dump(mode="json", by_alias=True)
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"plan v{view.plan_version} status={view.status} confirm={view.confirmation_state}",
    )


@run_app.command("assign")
def run_assign(
    run_id: str = typer.Option(..., "--run-id"),
    plan_version: int = typer.Option(..., "--plan-version"),
    role_id: str | None = typer.Option(None, "--role-id"),
    profile_id: str | None = typer.Option(None, "--profile-id"),
    binding: Annotated[
        list[str] | None,
        typer.Option(
            "--binding",
            help="roleId=profileId; repeat for multi-role plans (preferred over single --role-id)",
        ),
    ] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Save a draft assignment set and open a confirmation request when valid."""
    from agentforge.contracts.agents import RoleAssignmentPutItem
    from agentforge.planning.service import PlanningError, PlanningService

    _settings, engine, uow_fn = _run_service()
    put_items: list[dict[str, str]] = []
    for raw in binding or []:
        if "=" not in raw:
            typer.echo(f"Invalid --binding {raw!r}; expected roleId=profileId", err=True)
            raise typer.Exit(CONFIG_ERROR)
        rid, pid = raw.split("=", 1)
        put_items.append({"roleId": rid.strip(), "agentProfileId": pid.strip()})
    if not put_items:
        if not role_id or not profile_id:
            typer.echo("Provide --binding role=profile and/or --role-id + --profile-id", err=True)
            raise typer.Exit(CONFIG_ERROR)
        put_items.append({"roleId": role_id, "agentProfileId": profile_id})
    try:
        with uow_fn(engine) as uow:
            items = PlanningService(uow.session).put_assignments(
                run_id,
                plan_version=plan_version,
                items=[RoleAssignmentPutItem.model_validate(x) for x in put_items],
            )
            plan = PlanningService(uow.session).get_plan(run_id)
            payload = {
                "assignments": [i.model_dump(mode="json", by_alias=True) for i in items],
                "plan": plan.model_dump(mode="json", by_alias=True),
            }
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    creq = plan.confirmation.request_id if plan.confirmation else "-"
    emit(
        payload, as_json=json_out, human=f"assignmentVersion={plan.assignment_version} creq={creq}"
    )


@run_app.command("decide")
def run_decide(
    run_id: str = typer.Option(..., "--run-id"),
    decision: str = typer.Option(..., "--decision", help="approve|reject"),
    confirmation_request_id: str = typer.Option(..., "--confirmation-request-id"),
    plan_version: int = typer.Option(..., "--plan-version"),
    plan_hash: str = typer.Option(..., "--plan-hash"),
    assignment_version: int = typer.Option(..., "--assignment-version"),
    gate_policy_version: int = typer.Option(..., "--gate-policy-version"),
    status_version: int = typer.Option(..., "--status-version"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Decide a confirmation request. Approve enters preparing; does not start agents."""
    from agentforge.contracts.plans import PlanDecisionRequest
    from agentforge.planning.service import PlanningError, PlanningService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = PlanningService(uow.session).decide(
                run_id,
                PlanDecisionRequest.model_validate(
                    {
                        "decision": decision,
                        "confirmationRequestId": confirmation_request_id,
                        "planVersion": plan_version,
                        "planHash": plan_hash,
                        "assignmentVersion": assignment_version,
                        "gatePolicyVersion": gate_policy_version,
                        "statusVersion": status_version,
                    }
                ),
                actor="cli",
            )
            payload = view.model_dump(mode="json", by_alias=True)
    except PlanningError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"plan status={view.status} runConfirm={view.confirmation_state}",
    )


instance_app = typer.Typer(help="Agent instances / sessions / messages (D09)")
app.add_typer(instance_app, name="instance")


@instance_app.command("list")
def instance_list(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List role instances for a run."""
    from agentforge.instances.errors import InstanceError
    from agentforge.instances.preparation import ExecutionPreparationService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            items = ExecutionPreparationService(uow.session).list_instances(run_id)
            payload = [i.model_dump(mode="json", by_alias=True) for i in items]
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"instances={len(payload)}")


@instance_app.command("get")
def instance_get(
    instance_id: str = typer.Option(..., "--instance-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Query session, workspace, and current execution summary."""
    from agentforge.instances.errors import InstanceError
    from agentforge.instances.preparation import ExecutionPreparationService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = ExecutionPreparationService(uow.session).get_instance(instance_id)
            payload = {
                "instance": view["instance"].model_dump(mode="json", by_alias=True),
                "session": view["session"],
                "currentExecution": view["currentExecution"],
            }
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"instance={instance_id} lifecycle={payload['instance'].get('lifecycle')}",
    )


@instance_app.command("stop")
def instance_stop(
    instance_id: str = typer.Option(..., "--instance-id"),
    reason: str | None = typer.Option(None, "--reason"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Request stop. 202/accepted only - poll operation for completion."""
    from agentforge.contracts.agents import AgentInstanceActionRequest
    from agentforge.instances.actions import InstanceActionService
    from agentforge.instances.errors import InstanceError

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            accepted = InstanceActionService(uow.session).request_action(
                instance_id,
                AgentInstanceActionRequest.model_validate(
                    {"action": "request_stop", "reason": reason}
                ),
                actor="cli",
            )
            payload = accepted.model_dump(mode="json", by_alias=True)
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"accepted operation={accepted.operation_id} (not stopped yet)",
    )


@instance_app.command("operation")
def instance_operation(
    operation_id: str = typer.Option(..., "--operation-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Query persistent operation result. 202 accept != start/delivery complete."""
    from agentforge.instances.errors import InstanceError
    from agentforge.messaging.service import MessageService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = MessageService(uow.session).get_operation_status(operation_id)
            payload = view.model_dump(mode="json", by_alias=True)
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"operation={operation_id} status={view.status}")


@instance_app.command("messages")
def instance_messages(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Query business collaboration messages for a run."""
    from agentforge.instances.errors import InstanceError
    from agentforge.messaging.service import MessageService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            items = MessageService(uow.session).list_messages(run_id)
            payload = [i.model_dump(mode="json", by_alias=True) for i in items]
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"messages={len(payload)}")


@run_app.command("prepare")
def run_prepare(
    run_id: str = typer.Option(..., "--run-id"),
    plan_hash: str = typer.Option(..., "--plan-hash"),
    plan_version: int = typer.Option(..., "--plan-version"),
    assignment_version: int = typer.Option(..., "--assignment-version"),
    gate_policy_version: int = typer.Option(..., "--gate-policy-version"),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Idempotent prepare confirmed execution instances. Does not dispatch stage tasks."""
    from agentforge.contracts.agents import ExecutionRequest
    from agentforge.instances.errors import InstanceError
    from agentforge.instances.preparation import ExecutionPreparationService

    _settings, engine, uow_fn = _run_service()
    key = idempotency_key or f"{plan_hash}:{plan_version}:{assignment_version}"
    try:
        with uow_fn(engine) as uow:
            accepted = ExecutionPreparationService(uow.session).prepare(
                run_id,
                ExecutionRequest.model_validate(
                    {
                        "planHash": plan_hash,
                        "planVersion": plan_version,
                        "assignmentVersion": assignment_version,
                        "gatePolicyVersion": gate_policy_version,
                    }
                ),
                actor="cli",
                idempotency_key=key,
            )
            payload = accepted.model_dump(mode="json", by_alias=True)
    except InstanceError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=f"accepted operation={accepted.operation_id} (instances preparing)",
    )


@run_app.command("action")
def run_action(
    run_id: str = typer.Option(..., "--run-id"),
    action: str = typer.Option(..., "--action", help="pause|resume|cancel|replan"),
    expected_status_version: int = typer.Option(..., "--expected-status-version"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    reason: str | None = typer.Option(None, "--reason"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Accept run control intent only — does not claim paused/canceled verified."""
    from agentforge.contracts.runs import RunActionRequest
    from agentforge.driver.control import RunControlError, RunControlService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            from agentforge.storage.models import Run

            accepted = RunControlService(uow.session).request_action(
                run_id,
                RunActionRequest.model_validate(
                    {
                        "action": action,
                        "expectedStatusVersion": expected_status_version,
                        "idempotencyKey": idempotency_key,
                        "reason": reason,
                    }
                ),
                actor="user:cli",
            )
            payload = accepted.model_dump(mode="json", by_alias=True)
            # Surface current coordination phase without claiming native stop.
            run = uow.session.get(Run, run_id)
            phase = run.status if run is not None else None
            payload["coordinationPhase"] = phase
    except RunControlError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    human = f"accepted operation={accepted.operation_id} phase={phase} (not verified stop)"
    emit(payload, as_json=json_out, human=human)


@run_app.command("waits")
def run_waits(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List open waits for a run (bounded; not a full state snapshot)."""
    from agentforge.driver.control import RunControlError
    from agentforge.driver.queries import list_run_waits

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = list_run_waits(uow.session, run_id)
            payload = view.model_dump(mode="json", by_alias=True)
    except RunControlError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"openWaits={len(view.items)}")


@run_app.command("driver")
def run_driver_status(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Public driver status — no lease token."""
    from agentforge.driver.control import RunControlError
    from agentforge.driver.queries import get_driver_status

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = get_driver_status(uow.session, run_id)
            payload = view.model_dump(mode="json", by_alias=True)
    except RunControlError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload,
        as_json=json_out,
        human=(
            f"run={run_id} collaboration={view.collaboration_state} "
            f"waits={view.open_wait_count} wakes={view.pending_wake_count}"
        ),
    )


@run_app.command("recover")
def run_recover(
    run_id: str = typer.Option(..., "--run-id"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    reason: str | None = typer.Option(None, "--reason"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Open a recovery case for evidence collection."""
    from agentforge.recovery.errors import RecoveryError
    from agentforge.recovery.service import RecoveryService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            case = RecoveryService(uow.session).open_case(
                run_id,
                reason=reason or "cli_recovery_check",
                request_operation_id=idempotency_key,
                emit_outbox=True,
            )
            payload = case.model_dump(mode="json", by_alias=True)
    except RecoveryError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"case={case.case_id} status={case.status}")


@recovery_app.command("get")
def recovery_get(
    case_id: str = typer.Option(..., "--case-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show recovery report: observations, recommendation, applied decision."""
    from agentforge.recovery.errors import RecoveryError
    from agentforge.recovery.service import RecoveryService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            report = RecoveryService(uow.session).get_report(case_id)
            payload = report.model_dump(mode="json", by_alias=True)
    except RecoveryError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    rec = report.recommendation.action if report.recommendation else "-"
    emit(
        payload,
        as_json=json_out,
        human=f"case={case_id} status={report.case.status} recommend={rec}",
    )


@recovery_app.command("decide")
def recovery_decide(
    case_id: str = typer.Option(..., "--case-id"),
    action: str = typer.Option(..., "--action"),
    context_hash: str = typer.Option(..., "--context-hash"),
    case_version: int = typer.Option(..., "--case-version"),
    expected_status_version: int = typer.Option(..., "--expected-status-version"),
    idempotency_key: str = typer.Option(..., "--idempotency-key"),
    reason: str | None = typer.Option(None, "--reason"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Apply an explicit recovery decision with version/hash fencing."""
    from agentforge.contracts.recovery import RecoveryDecisionRequest
    from agentforge.recovery.errors import RecoveryError
    from agentforge.recovery.service import RecoveryService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            accepted = RecoveryService(uow.session).apply_decision(
                case_id,
                RecoveryDecisionRequest.model_validate(
                    {
                        "decisionKey": idempotency_key,
                        "decision": action,
                        "caseVersion": case_version,
                        "contextHash": context_hash,
                        "expectedStatusVersion": expected_status_version,
                        "idempotencyKey": idempotency_key,
                        "reason": reason,
                    }
                ),
                actor="user:cli",
            )
            payload = accepted.model_dump(mode="json", by_alias=True)
    except RecoveryError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"accepted decision operation={accepted.operation_id}")


@driver_app.command("sweep")
def driver_sweep(
    once: bool = typer.Option(True, "--once/--loop", help="Single maintenance pass"),
    limit: int = typer.Option(50, "--limit", min=1, max=500),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Trusted local maintenance sweep — does not skip authorization or invent stops."""
    from agentforge.driver.sweep import sweep_once

    if not once:
        typer.echo("Only --once is supported in this release", err=True)
        raise typer.Exit(CONFIG_ERROR)
    from dataclasses import asdict

    _settings, engine, _uow_fn = _run_service()
    report = sweep_once(engine, limit=limit)
    payload = asdict(report)
    emit(payload, as_json=json_out, human=f"sweep complete limit={limit}")


@driver_app.command("advance-replay-floor")
def driver_advance_replay_floor(
    run_id: str = typer.Option(..., "--run-id"),
    new_floor: int = typer.Option(..., "--new-floor", min=0),
    delete_online: bool = typer.Option(
        False, "--delete-online", help="Only after archive watermark covers the range"
    ),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Advance SSE replay floor. Default does not delete audit events."""
    from agentforge.streaming.retention import RetentionError, advance_replay_floor

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            window = advance_replay_floor(
                uow.session,
                run_id=run_id,
                new_floor=new_floor,
                delete_online=delete_online,
            )
    except RetentionError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    payload = {
        "runId": window.run_id,
        "replayFloorSequence": window.replay_floor_sequence,
        "lastArchivedSequence": window.last_archived_sequence,
        "retentionVersion": window.retention_version,
        "latestSequence": window.latest_sequence,
    }
    emit(
        payload,
        as_json=json_out,
        human=f"floor={window.replay_floor_sequence} archived={window.last_archived_sequence}",
    )


stage_app = typer.Typer(help="Stage gates / submissions / reviews (D10)")
app.add_typer(stage_app, name="stage")


@stage_app.command("list")
def stage_list(
    run_id: str = typer.Option(..., "--run-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List stages and blocked waiting reasons for a run."""
    from agentforge.stages.service import StageService

    _settings, engine, uow_fn = _run_service()
    with uow_fn(engine) as uow:
        items = StageService(uow.session).list_stages(run_id)
        payload = [i.model_dump(mode="json", by_alias=True) for i in items]
    emit(payload, as_json=json_out, human=f"stages={len(payload)}")


@stage_app.command("get")
def stage_get(
    stage_id: str = typer.Option(..., "--stage-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Show current cycle, candidates, and gate status."""
    from agentforge.stages.errors import StageError
    from agentforge.stages.service import StageService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            view = StageService(uow.session).get_stage(stage_id)
            payload = {
                "stage": view["stage"].model_dump(mode="json", by_alias=True),
                "reviewCycle": None
                if view["reviewCycle"] is None
                else view["reviewCycle"].model_dump(mode="json", by_alias=True),
                "candidateSet": None
                if view["candidateSet"] is None
                else view["candidateSet"].model_dump(mode="json", by_alias=True),
                "writeAccessClosed": view["writeAccessClosed"],
            }
    except StageError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        payload, as_json=json_out, human=f"stage={stage_id} status={payload['stage'].get('status')}"
    )


@stage_app.command("submit")
def stage_submit(
    stage_id: str = typer.Option(..., "--stage-id"),
    work_package_id: str = typer.Option(..., "--work-package-id"),
    attempt_id: str = typer.Option(..., "--attempt-id"),
    idempotency_key: str | None = typer.Option(None, "--idempotency-key"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Accept submission intent only. No --force-pass."""
    from agentforge.contracts.stages import StageSubmissionRequest
    from agentforge.stages.errors import StageError
    from agentforge.stages.service import StageService

    _settings, engine, uow_fn = _run_service()
    try:
        with uow_fn(engine) as uow:
            accepted = StageService(uow.session).submit(
                stage_id,
                StageSubmissionRequest.model_validate(
                    {
                        "workPackageIds": [work_package_id],
                        "attemptRefs": [attempt_id],
                        "idempotencyKey": idempotency_key,
                    }
                ),
                submitter_ref="cli",
            )
            payload = accepted.model_dump(mode="json", by_alias=True)
    except StageError as exc:
        typer.echo(f"{exc.code}: {exc.message}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"accepted operation={accepted.operation_id}")


@stage_app.command("rework")
def stage_rework(
    stage_id: str = typer.Option(..., "--stage-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List rework orders and remaining rounds."""
    from agentforge.stages.service import StageService

    _settings, engine, uow_fn = _run_service()
    with uow_fn(engine) as uow:
        items = StageService(uow.session).list_rework_orders(stage_id)
        payload = [i.model_dump(mode="json", by_alias=True) for i in items]
    emit(payload, as_json=json_out, human=f"reworkOrders={len(payload)}")


@builtin_app.command("status")
def builtin_status(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show builtin executor feature flag and disabled optional engines."""
    from agentforge.adapters.registry import get_adapter
    from agentforge.builtin.deepagents_bridge import (
        deep_agents_support_matrix,
        try_import_create_deep_agent,
    )
    from agentforge.builtin.delegates import delegation_policy
    from agentforge.builtin.profiles import BUILTIN_ADAPTER_ID, is_builtin_enabled
    from agentforge.builtin.worker import probe_builtin_worker

    settings = load_settings()
    adapter = get_adapter(BUILTIN_ADAPTER_ID)
    matrix = adapter.validate_capabilities("builtin_default")
    payload = {
        "featureEnabled": is_builtin_enabled(settings),
        "expectedAlembicRevision": settings.expected_alembic_revision,
        "adapterId": BUILTIN_ADAPTER_ID,
        "productKind": "platform_builtin",
        "countsTowardExternalT0": False,
        "worker": probe_builtin_worker(settings),
        "deepAgents": deep_agents_support_matrix(),
        "deepAgentsPackage": try_import_create_deep_agent(),
        "delegation": delegation_policy(),
        "capabilities": matrix.capabilities,
        "limits": matrix.limits,
        "note": "Passive status only — no model/tool/worker side effects",
    }
    emit(
        payload,
        as_json=json_out,
        human=(
            f"builtin={'on' if payload['featureEnabled'] else 'off'} "
            f"deepAgents=disabled delegation=unsupported"
        ),
    )


@builtin_app.command("profile")
def builtin_profile(
    action: Annotated[str, typer.Argument(help="register|validate")],
    config: Annotated[Path | None, typer.Option("--config", help="builtin-profile.json")] = None,
    profile_id: str | None = typer.Option(None, "--profile"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Register or passively validate a builtin profile (no model calls)."""
    from agentforge.builtin.deepagents_bridge import assert_deep_agents_not_enabled
    from agentforge.builtin.profiles import (
        BuiltinExecutorProfile,
        compute_profile_config_hash,
        default_disabled_profile,
        framework_fingerprint,
        validate_builtin_profile,
    )

    settings = load_settings()
    if action not in {"register", "validate"}:
        typer.echo("action must be register|validate", err=True)
        raise typer.Exit(CONFIG_ERROR)

    if config is not None:
        raw = json.loads(config.read_text(encoding="utf-8"))
        if "frameworkFingerprint" not in raw:
            raw["frameworkFingerprint"] = framework_fingerprint()
        if "configHash" not in raw:
            body = {k: v for k, v in raw.items() if k != "configHash"}
            raw["configHash"] = compute_profile_config_hash(body)
        if "profileId" not in raw and profile_id:
            raw["profileId"] = profile_id
        profile = BuiltinExecutorProfile.model_validate(raw)
    else:
        profile = default_disabled_profile(profile_id=profile_id or "builtin_default")

    try:
        assert_deep_agents_not_enabled(profile)
        validate_builtin_profile(profile, settings=settings)
    except (ValueError, Exception) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from exc

    payload = {
        "action": action,
        "profile": profile.model_dump(mode="json", by_alias=True),
        "passive": True,
        "modelCalled": False,
        "persisted": False,
        "detail": (
            "validate-only: persistence requires an enabled control DB session; "
            "register currently validates and prints the immutable snapshot"
            if action == "register"
            else "profile validated passively"
        ),
    }
    emit(payload, as_json=json_out, human=f"profile={profile.profile_id} ok")


@builtin_app.command("session")
def builtin_session(
    action: Annotated[str, typer.Argument(help="inspect")],
    instance_id: str | None = typer.Option(None, "--instance"),
    session_ref: str | None = typer.Option(None, "--session-ref"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Inspect a durable builtin session (read-only)."""
    from sqlalchemy import select

    from agentforge.builtin.inspection import inspect_builtin_execution
    from agentforge.builtin.repository import BuiltinRepository
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.models import BuiltinSessionRow
    from agentforge.storage.uow import unit_of_work_connection

    if action != "inspect":
        typer.echo("only session inspect is supported", err=True)
        raise typer.Exit(CONFIG_ERROR)
    settings = load_settings()
    if not settings.builtin_executor_enabled:
        emit(
            {
                "status": "unsupported",
                "detail": "builtin_executor_enabled=false",
                "instanceId": instance_id,
                "sessionRef": session_ref,
            },
            as_json=json_out,
            human="builtin feature off",
        )
        return
    engine = create_database_engine(settings)
    if engine is None:
        typer.echo("Database not configured", err=True)
        raise typer.Exit(DEPENDENCY_UNAVAILABLE)
    with unit_of_work_connection(engine) as uow:
        repo = BuiltinRepository(uow.session)
        row = None
        if session_ref:
            view = repo.get_current_session(session_ref=session_ref)
            payload_view = view.model_dump(mode="json", by_alias=True) if view else None
            inspect = inspect_builtin_execution(repo, session_ref=session_ref) if view else None
        elif instance_id:
            row = uow.session.scalar(
                select(BuiltinSessionRow)
                .where(BuiltinSessionRow.instance_id == instance_id)
                .order_by(BuiltinSessionRow.updated_at.desc())
            )
            payload_view = None
            inspect = None
            if row is not None:
                view = repo.get_current_session(session_ref=row.session_ref)
                payload_view = view.model_dump(mode="json", by_alias=True) if view else None
                inspect = inspect_builtin_execution(repo, session_ref=row.session_ref)
        else:
            typer.echo("provide --instance or --session-ref", err=True)
            raise typer.Exit(CONFIG_ERROR)
        payload = {
            "session": payload_view,
            "inspection": inspect,
        }
    emit(payload, as_json=json_out, human="builtin session inspect")


@observability_app.command("status")
def observability_status_cmd(json_out: bool = typer.Option(False, "--json")) -> None:
    """Show collector cache, draft goals, and resource admission (passive)."""
    from agentforge.capacity.admission import evaluate_resource_admission
    from agentforge.observability.collectors import (
        observability_status,
        refresh_collector_snapshot,
    )
    from agentforge.observability.slis import evaluate_goal_set, reference_goal_set

    settings = load_settings()
    refresh_collector_snapshot(state_dir=settings.state_dir, force=True)
    goals = reference_goal_set()
    payload = {
        **observability_status(),
        "goalSetVersion": goals.goal_set_version,
        "goalEvaluation": evaluate_goal_set(goals, measurements={}),
        "resourceAdmission": evaluate_resource_admission(settings, intent="status").as_dict(),
    }
    emit(payload, as_json=json_out, human="observability status (passive)")


@alerts_app.command("list")
def alerts_list_cmd(json_out: bool = typer.Option(False, "--json")) -> None:
    from agentforge.observability.alerts import evaluate_alert_rules, list_alerts
    from agentforge.observability.collectors import refresh_collector_snapshot

    settings = load_settings()
    refresh_collector_snapshot(state_dir=settings.state_dir, force=True)
    payload = {"alerts": list_alerts(), "evaluation": evaluate_alert_rules()}
    emit(payload, as_json=json_out, human=f"alerts={len(payload['alerts'])}")


@alerts_app.command("ack")
def alerts_ack_cmd(
    fingerprint: Annotated[str, typer.Argument()],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.observability.alerts import ack_alert

    try:
        payload = ack_alert(fingerprint=fingerprint, actor_ref="user:cli")
    except KeyError:
        typer.echo(f"alert not found: {fingerprint}", err=True)
        raise typer.Exit(FAILURE) from None
    emit(payload, as_json=json_out, human=f"acked={fingerprint}")


@eval_app.command("plan")
def eval_plan_cmd(
    case: str | None = typer.Option(None, "--case"),
    seed: int = typer.Option(17, "--seed"),
    repeats: int = typer.Option(2, "--repeats"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Freeze an evaluation plan (execute=false, not authorized)."""
    from agentforge.evaluation.plans import freeze_experiment_plan
    from agentforge.evaluation.repository import EvaluationRepository

    settings = load_settings()
    plan = freeze_experiment_plan(
        case_ids=[case] if case else ["doc-python-fix-v1"],
        repeats_per_strategy=repeats,
        schedule_seed=seed,
    )
    EvaluationRepository(state_dir=settings.state_dir).save_plan(plan)
    emit(
        plan.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"plan={plan.plan_id} trials={plan.planned_trial_count} execute=false",
    )


@eval_app.command("report")
def eval_report_cmd(
    plan_id: str = typer.Option(..., "--plan-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.evaluation.reports import build_experiment_report
    from agentforge.evaluation.repository import EvaluationRepository

    settings = load_settings()
    repo = EvaluationRepository(state_dir=settings.state_dir)
    plan = repo.get_plan(plan_id)
    if plan is None:
        typer.echo(f"plan not found: {plan_id}", err=True)
        raise typer.Exit(FAILURE)
    trials = repo.list_trials("exp_" + plan.plan_id.removeprefix("eplan_"))
    if not trials:
        trials = repo.list_trials(plan.plan_id)
    report = build_experiment_report(plan=plan, trials=trials, measured=False)
    emit(report, as_json=json_out, human=f"planned={report['plannedTrialCount']}")


@capacity_app.command("plan")
def capacity_plan_cmd(
    layer: str = typer.Option("control_plane", "--layer"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.capacity.environment import capture_environment_manifest
    from agentforge.capacity.workloads import plan_capacity_experiment

    settings = load_settings()
    if layer not in {"control_plane", "real_product", "mixed_fault"}:
        typer.echo("layer must be control_plane|real_product|mixed_fault", err=True)
        raise typer.Exit(CONFIG_ERROR)
    plan = plan_capacity_experiment(layer=layer, name=f"{layer}-cli")  # type: ignore[arg-type]
    payload = {
        "plan": plan,
        "environment": capture_environment_manifest(state_dir=settings.state_dir),
        "execute": False,
    }
    emit(payload, as_json=json_out, human=f"capacity layer={layer} execute=false")


@cleanup_app.command("preview")
def cleanup_preview_cmd(json_out: bool = typer.Option(False, "--json")) -> None:
    """Read-only cleanup preview — does not mark candidates or delete files."""
    from agentforge.lifecycle.planner import preview_cleanup
    from agentforge.lifecycle.repository import LifecycleRepository
    from agentforge.queries.authorization import api_principal
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    settings = load_settings()
    engine = create_database_engine(settings)
    principal = api_principal(actor_ref="user:cli")
    if engine is None:
        preview = preview_cleanup(None, principal)
    else:
        with unit_of_work_connection(engine) as uow:
            preview = preview_cleanup(uow.session, principal)
    LifecycleRepository(state_dir=settings.state_dir).save_preview(preview)
    emit(
        preview.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=(
            f"preview={preview.preview_id} coverage={preview.reference_coverage} "
            f"mutated={preview.candidate_state_mutated} physical={preview.physical_delete_allowed}"
        ),
    )


@cleanup_app.command("status")
def cleanup_status_cmd(
    operation_id: str = typer.Option(..., "--operation-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.lifecycle.repository import LifecycleRepository

    settings = load_settings()
    op = LifecycleRepository(state_dir=settings.state_dir).get_operation(operation_id)
    if op is None:
        typer.echo(f"operation not found: {operation_id}", err=True)
        raise typer.Exit(FAILURE)
    emit(op.model_dump(mode="json", by_alias=True), as_json=json_out, human=op.status)


@release_app.command("inspect")
def release_inspect(
    manifest: Annotated[Path, typer.Option("--manifest", exists=True, dir_okay=False)],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    import json as _json

    from agentforge.operations.compatibility import (
        capture_version_vector,
        evaluate_compatibility,
    )
    from agentforge.operations.releases import ReleaseError, validate_release_manifest

    try:
        data = _json.loads(manifest.read_text(encoding="utf-8"))
        parsed = validate_release_manifest(data)
    except (ReleaseError, ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(FAILURE) from None
    actual = capture_version_vector(package_version=parsed.package_version)
    report = evaluate_compatibility(required=parsed, actual=actual)
    payload = {
        "manifest": parsed.model_dump(mode="json", by_alias=True),
        "compatibility": report.model_dump(mode="json", by_alias=True),
    }
    emit(
        payload,
        as_json=json_out,
        human=f"release={parsed.release_id} decision={report.decision}",
    )


@install_app.command("plan")
def install_plan(
    target: Annotated[Path, typer.Option("--target")],
    manifest: Annotated[Path | None, typer.Option("--manifest")] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    import json as _json

    from agentforge.operations.preflight import prepare_install

    release = None
    if manifest is not None:
        release = _json.loads(manifest.read_text(encoding="utf-8"))
    result = prepare_install(target_state_dir=target, release=release)
    emit(
        result.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"ok={result.ok} blockers={len(result.blockers)}",
    )
    if not result.ok:
        raise typer.Exit(FAILURE)


@install_app.command("initialize")
def install_initialize(
    target: Annotated[Path, typer.Option("--target")],
    release_id: str | None = typer.Option(None, "--release-id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.install import initialize_installation
    from agentforge.operations.releases import ReleaseError

    try:
        anchor = initialize_installation(state_dir=target, release_id=release_id)
    except ReleaseError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        anchor.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"installation={anchor.installation_id} (gate starts blocked)",
    )


@components_app.command("status")
def components_status(
    mode: str = typer.Option("dev", "--mode"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.runtime.health import health_snapshot, worker_identities

    settings = load_settings()
    rows = health_snapshot(mode, settings=settings)
    identities = {
        name: worker_identities(settings, name) for name in ("graph-driver", "queue-worker")
    }
    emit(
        {"components": rows, "workerIdentities": identities},
        as_json=json_out,
        human=f"components={len(rows)}",
    )


@components_app.command("start")
def components_start(
    component: Annotated[str, typer.Argument(help="queue-worker|graph-driver")],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.runtime.supervisor import SupervisorError, start_owned_component

    settings = load_settings()
    try:
        result = start_owned_component(component, mode=settings.run_mode, settings=settings)
    except SupervisorError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(result, as_json=json_out, human=str(result["detail"]))


@components_app.command("stop")
def components_stop(
    component: Annotated[str, typer.Argument(help="queue-worker|graph-driver")],
    registration_id: Annotated[str, typer.Option("--registration-id")],
    process_key: Annotated[str, typer.Option("--process-key")],
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.runtime.supervisor import SupervisorError, stop_owned_component

    try:
        result = stop_owned_component(
            component,
            settings=load_settings(),
            identity={"registrationId": registration_id, "processKey": process_key},
        )
    except SupervisorError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(result, as_json=json_out, human=str(result["detail"]))


@gate_app.command("status")
def gate_status(json_out: bool = typer.Option(False, "--json")) -> None:
    from agentforge.operations.gates import effective_gate_mode, load_maintenance_gate

    settings = load_settings()
    gate = load_maintenance_gate(settings)
    payload = {
        "effectiveMode": effective_gate_mode(settings),
        "gate": None if gate is None else gate.model_dump(mode="json", by_alias=True),
    }
    emit(
        payload,
        as_json=json_out,
        human=f"gate={payload['effectiveMode']}",
    )


@gate_app.command("resume")
def gate_resume(
    actor: str = typer.Option(..., "--actor"),
    acknowledge_risks: bool = typer.Option(False, "--acknowledge-risks"),
    verified: bool = typer.Option(False, "--verified"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.gates import GateError, resume_after_verified_maintenance

    settings = load_settings()
    try:
        gate = resume_after_verified_maintenance(
            settings,
            actor_ref=actor,
            acknowledge_risks=acknowledge_risks,
            verified=verified,
        )
    except GateError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        gate.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"gate={gate.mode}",
    )


@backup_app.command("plan")
def backup_plan(
    authorize_dump: bool = typer.Option(False, "--authorize-dump"),
    authorize_upload: bool = typer.Option(False, "--authorize-upload"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.backup import plan_backup_snapshot

    plan = plan_backup_snapshot(
        authorize_database_dump=authorize_dump,
        authorize_external_upload=authorize_upload,
    )
    emit(plan, as_json=json_out, human=f"ok={plan['ok']} blockers={plan['blockers']}")
    if not plan["ok"]:
        raise typer.Exit(FAILURE)


@backup_app.command("policy")
def backup_policy_cmd(
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.backup_policy import plan_backup_policy

    policy = plan_backup_policy()
    emit(
        policy.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=(
            f"policy={policy.policy_id} scheduleAuthorized={policy.schedule_authorized} "
            f"daily={policy.daily_enabled}"
        ),
    )


@restore_app.command("plan")
def restore_plan_cmd(
    target: Annotated[Path, typer.Option("--target")],
    source_snapshot: str = typer.Option(..., "--source-snapshot"),
    database_url: str = typer.Option(..., "--database-url"),
    authorize: bool = typer.Option(False, "--authorize-restore"),
    empty_database_attested: bool = typer.Option(False, "--empty-database-attested"),
    output: Annotated[Path | None, typer.Option("--output")] = None,
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.restore import RestoreError, prepare_restore_plan

    try:
        plan = prepare_restore_plan(
            source_snapshot_id=source_snapshot,
            target_state_dir=target,
            target_database_url=database_url,
            authorize_restore=authorize,
            empty_database_attested=empty_database_attested,
        )
    except RestoreError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(plan.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
    emit(
        plan.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"plan={plan.plan_id} status={plan.status} blockers={len(plan.blockers)}",
    )
    if plan.status != "prepared":
        raise typer.Exit(FAILURE)


@restore_app.command("database")
def restore_database_cmd(
    plan_file: Annotated[Path, typer.Option("--plan-file", exists=True, dir_okay=False)],
    archive: Annotated[Path, typer.Option("--archive", exists=True, dir_okay=False)],
    plan_hash: str = typer.Option(..., "--plan-hash"),
    authorize: bool = typer.Option(False, "--authorize-restore"),
    execute: bool = typer.Option(False, "--execute"),
    database_url_env: str = typer.Option("AGENTFORGE_RESTORE_DATABASE_URL", "--database-url-env"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Restore an approved plan into its isolated empty target; keep dispatch gated."""
    import os

    from agentforge.contracts.restore import RestorePlan
    from agentforge.operations.restore import RestoreError, restore_database_archive

    try:
        plan = RestorePlan.model_validate_json(plan_file.read_text(encoding="utf-8"))
        result = restore_database_archive(
            plan=plan,
            archive_path=archive,
            unpack_root=archive.parent,
            authorize_restore=authorize,
            expected_plan_hash=plan_hash,
            execute_restore=execute,
            target_database_url=os.environ.get(database_url_env),
        )
    except (RestoreError, ValueError, OSError) as exc:
        message = (
            exc.message if isinstance(exc, RestoreError) else "Invalid restore plan or archive"
        )
        typer.echo(message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(result, as_json=json_out, human=str(result["detail"]))
    if not result["ok"]:
        raise typer.Exit(FAILURE)


@upgrade_app.command("plan")
def upgrade_plan_cmd(
    to_version: str = typer.Option(..., "--to-version"),
    to_revision: str = typer.Option(..., "--to-revision"),
    verified_backup: bool = typer.Option(False, "--verified-backup"),
    side_by_side: bool = typer.Option(False, "--side-by-side"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.upgrade import plan_upgrade

    plan = plan_upgrade(
        to_package_version=to_version,
        to_alembic_revision=to_revision,
        verified_backup_available=verified_backup,
        side_by_side_release_ready=side_by_side,
    )
    emit(
        plan.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"plan={plan.plan_id} blockers={len(plan.blockers)}",
    )
    if plan.blockers:
        raise typer.Exit(FAILURE)


@rotate_app.command("prepare")
def rotate_prepare_cmd(
    purpose: str = typer.Option(..., "--purpose"),
    secret_ref: str = typer.Option(..., "--secret-ref"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.rotation import RotationError, prepare_secret_rotation

    try:
        plan = prepare_secret_rotation(purpose=purpose, secret_ref=secret_ref)
    except RotationError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        plan.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"rotation={plan.rotation_id} status={plan.status}",
    )


@ops_app.command("status")
def ops_status_cmd(json_out: bool = typer.Option(False, "--json")) -> None:
    from agentforge.operations.drills import ops_combined_status

    settings = load_settings()
    payload = ops_combined_status(settings)
    emit(
        payload,
        as_json=json_out,
        human=(
            f"gate={payload['gateMode']} admission={payload['admission']} "
            f"fullStackReady={payload['fullStackReady']}"
        ),
    )


@ops_app.command("drill")
def ops_drill_cmd(
    target: Annotated[Path, typer.Option("--target")],
    source_snapshot: str = typer.Option(..., "--source-snapshot"),
    database_url: str = typer.Option(..., "--database-url"),
    cutoff: str | None = typer.Option(None, "--cutoff"),
    authorize_restore: bool = typer.Option(False, "--authorize-restore"),
    empty_database_attested: bool = typer.Option(
        False,
        "--empty-database-attested",
        help="Caller measured empty isolated DB; never use for business agentforge DB",
    ),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.operations.drills import DrillError, run_isolated_restore_drill

    try:
        report = run_isolated_restore_drill(
            target_state_dir=target,
            source_snapshot_id=source_snapshot,
            target_database_url=database_url,
            consistency_cutoff_at=cutoff,
            authorize_restore=authorize_restore,
            empty_database_attested=empty_database_attested,
        )
    except DrillError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        report.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"drill={report.drill_id} status={report.status} measured={report.objectives.measured}",
    )
    if report.status in {"failed", "not_measured"}:
        raise typer.Exit(FAILURE)


@qa_app.command("scope")
def qa_scope_cmd(
    disable_be13: bool = typer.Option(True, "--disable-be13/--enable-be13"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.quality.scope import ScopeError, freeze_release_scope

    try:
        scope = freeze_release_scope(disable_be13=disable_be13)
    except ScopeError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        scope.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"scope={scope.scope_id} reqs={len(scope.requirement_ids)}",
    )


@qa_app.command("candidate")
def qa_candidate_cmd(
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.quality.candidates import CandidateError, freeze_candidate
    from agentforge.quality.scope import freeze_release_scope

    scope = freeze_release_scope()
    try:
        cand = freeze_candidate(scope=scope)
    except CandidateError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    emit(
        cand.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"candidate={cand.candidate_id}",
    )


@qa_app.command("gate")
def qa_gate_cmd(
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Evaluate an empty evidence set — expect needs_verification (demo / fail-closed)."""
    import hashlib
    import json as _json

    from agentforge.contracts.quality import VerifiedEvidenceSet
    from agentforge.quality.gate import evaluate_release_gate
    from agentforge.quality.scope import freeze_release_scope

    scope = freeze_release_scope()
    body = {"candidateId": "cand_demo", "scopeHash": scope.scope_hash, "results": []}
    set_hash = hashlib.sha256(
        _json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    evidence = VerifiedEvidenceSet(
        set_hash=set_hash,
        candidate_id="cand_demo",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_release_gate(evidence, scope)
    emit(
        evaluation.model_dump(mode="json", by_alias=True),
        as_json=json_out,
        human=f"decision={evaluation.decision} eligible={evaluation.release_eligible}",
    )


@qa_app.command("campaign")
def qa_campaign_cmd(
    execute: bool = typer.Option(False, "--execute"),
    authorize: bool = typer.Option(False, "--authorize"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    from agentforge.quality.authorization import AuthorizationError, authorize_campaign_plan
    from agentforge.quality.candidates import freeze_candidate
    from agentforge.quality.runner import resume_campaign
    from agentforge.quality.schedule import build_campaign_plan, expand_required_cases
    from agentforge.quality.scope import freeze_release_scope

    scope = freeze_release_scope()
    cand = freeze_candidate(scope=scope)
    plan = build_campaign_plan(candidate_id=cand.candidate_id, scope=scope, execute=False)
    try:
        plan = authorize_campaign_plan(plan, authorize=authorize, execute=execute)
    except AuthorizationError as exc:
        typer.echo(exc.message, err=True)
        raise typer.Exit(FAILURE) from None
    # Only schedule a tiny sample of cases for CLI status (full matrix remains in plan hash).
    cases = expand_required_cases(scope)[:3]
    result = resume_campaign(plan, scope_cases=cases)
    emit(
        {"plan": plan.model_dump(mode="json", by_alias=True), "run": result},
        as_json=json_out,
        human=(
            f"plan={plan.plan_id} auth={plan.authorization_status} "
            f"blocked={result['blocked']} notRun={result['notRun']}"
        ),
    )


@qa_app.command("t0")
def qa_t0_cmd(
    execute: bool = typer.Option(False, "--execute"),
    authorize: bool = typer.Option(False, "--authorize"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Dual-product T0 dry status — default execute=false, no forged Runs."""
    from agentforge.quality.scenarios.t0 import run_dual_product_task, verify_t0_chain

    task = run_dual_product_task(products=[], execute=execute, authorize=authorize)
    chain = verify_t0_chain({"products": [], "execute": execute})
    emit(
        {"task": task, "chain": chain},
        as_json=json_out,
        human=(
            f"t0={task['status']} chain={chain['decision']} "
            f"gaps={len(chain['gaps'])} releaseEligible={chain['releaseEligible']}"
        ),
    )


@qa_app.command("matrix")
def qa_matrix_cmd(
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Expand required FR/F/QF matrix for current scope (all cells start not_run)."""
    from agentforge.quality.matrix import audit_matrix_coverage, expand_required_matrix
    from agentforge.quality.scope import freeze_release_scope

    scope = freeze_release_scope()
    matrix = expand_required_matrix(scope)
    audit = audit_matrix_coverage(scope, matrix=matrix)
    emit(
        {"matrix": matrix, "audit": audit},
        as_json=json_out,
        human=(
            f"cells={matrix['denominator']} coverageOk={audit['ok']} "
            f"missing={len(audit['missingCellIds'])}"
        ),
    )


@qa_app.command("status")
def qa_status_cmd(
    json_out: bool = typer.Option(False, "--json"),
    probe_db: bool = typer.Option(True, "--probe-db/--no-probe-db"),
) -> None:
    """Honest D20 release-admission status — never claims admission passed."""
    from agentforge.quality.status import build_release_admission_status

    settings = load_settings()
    payload = build_release_admission_status(settings, probe_database=probe_db)
    emit(
        payload,
        as_json=json_out,
        human=(
            f"admissionPassed={payload['releaseAdmissionPassed']} "
            f"eligible={payload['releaseEligible']} "
            f"decision={payload['decision']} "
            f"db={payload['database']['status']} "
            f"envCaughtUp={payload['environmentCaughtUpWithSource']}"
        ),
    )


@qa_app.command("report")
def qa_report_cmd(
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Persist empty-evidence gate + readiness summary (not a release approval)."""
    import hashlib
    import json as _json

    from agentforge.contracts.quality import VerifiedEvidenceSet
    from agentforge.quality.reports import (
        build_release_evidence_index,
        evaluate_campaign,
        persist_gate_evaluation,
        render_acceptance_summary,
    )
    from agentforge.quality.scope import freeze_release_scope

    scope = freeze_release_scope()
    body = {"candidateId": "cand_cli", "scopeHash": scope.scope_hash, "results": []}
    set_hash = hashlib.sha256(
        _json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    evidence = VerifiedEvidenceSet(
        set_hash=set_hash,
        candidate_id="cand_cli",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_campaign(evidence=evidence, scope=scope)
    path = persist_gate_evaluation(evaluation)
    index = build_release_evidence_index(
        candidate_id="cand_cli",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        evidence_set_hash=evidence.set_hash,
        evaluation=evaluation,
    )
    summary = render_acceptance_summary(evaluation=evaluation, index=index)
    emit(
        {"evaluation": evaluation.model_dump(mode="json", by_alias=True), "summary": summary},
        as_json=json_out,
        human=(
            f"decision={evaluation.decision} published={evaluation.published} gateFile={path.name}"
        ),
    )
