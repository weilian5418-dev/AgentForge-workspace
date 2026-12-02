"""DeepSeek Harness adapter (T0 candidate).

Discovers the desktop install and bundled `dsh.cmd`. Uses isolated DSH_HOME +
headless `--json` for session/task drive. Refuses the user's shared `~/.dsh`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agentforge.adapters.base import AdapterCapabilityMatrix
from agentforge.adapters.dsh_runtime import (
    DshRuntimeError,
    bootstrap_headless_profile,
    build_headless_command,
    headless_env,
    parse_headless_result,
    resolve_isolated_home,
    run_headless,
    shared_dsh_home,
)
from agentforge.adapters.host_paths import (
    exe_from_display_icon,
    first_existing,
    read_text_if_exists,
    uninstall_display_entries,
    windows_native_envs,
)
from agentforge.adapters.results import (
    failed,
    operation_outcome,
    outcome,
    succeeded,
    unknown,
    unsupported,
)

ADAPTER_ID = "deepseek_harness_agent"
ADAPTER_VERSION = "0.1.0"
PRODUCT_ID = "deepseek_harness"

# In-process session ledger for headless one-shot runs (not a private product attach).
# Durable JSON under state_dir rebuilds bindings after process restart; it still
# cannot replace live process inspection.
_SESSIONS: dict[str, dict[str, Any]] = {}


def _state_root() -> Path:
    from agentforge.core.config import Settings

    return Settings().state_dir.expanduser().resolve()


def _safe_ref(session_ref: str) -> str:
    cleaned = "".join(ch for ch in session_ref if ch.isalnum() or ch in {"_", "-", "."})
    return cleaned or "session"


def _session_dir() -> Path:
    path = _state_root() / "dsh_sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _supervisor() -> Any:
    from agentforge.adapters.process_supervisor import get_process_supervisor

    return get_process_supervisor(_state_root() / "executions")


def _persist_session(session_ref: str, meta: dict[str, Any]) -> None:
    safe = {"running": False, **{k: v for k, v in meta.items() if k != "events"}}
    events = meta.get("events") or []
    if isinstance(events, list) and events:
        safe["events"] = events[-20:]
    (_session_dir() / f"{_safe_ref(session_ref)}.json").write_text(
        json.dumps(safe, ensure_ascii=False), encoding="utf-8"
    )


def _load_session(session_ref: str) -> dict[str, Any] | None:
    meta = _SESSIONS.get(session_ref)
    if meta is not None:
        return meta
    path = _session_dir() / f"{_safe_ref(session_ref)}.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    payload.setdefault("running", False)
    payload.setdefault("events", [])
    _SESSIONS[session_ref] = payload
    return payload


def _home() -> Path:
    return Path.home()


def _shared_dsh_home() -> Path:
    return shared_dsh_home()


def _candidate_desktop_exes() -> list[Path]:
    env = os.environ.get("AGENTFORGE_DSH_EXE")
    paths: list[Path] = []
    if env:
        paths.append(Path(env))
    paths.extend(
        [
            Path(r"D:\LeStoreDownload\DSH\DeepSeek Harness.exe"),
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs"
            / "DeepSeek Harness"
            / "DeepSeek Harness.exe",
        ]
    )
    for entry in uninstall_display_entries(name_substr="DeepSeek Harness"):
        icon_exe = exe_from_display_icon(entry.get("displayIcon", ""))
        if icon_exe is not None:
            paths.append(icon_exe)
        loc = entry.get("installLocation") or ""
        if loc:
            paths.append(Path(loc) / "DeepSeek Harness.exe")
    return paths


def resolve_dsh_cli(installation_ref: str | Path | None = None) -> Path | None:
    """Locate bundled or PATH `dsh` without launching a task profile."""
    env = os.environ.get("AGENTFORGE_DSH_BIN")
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env))
    which = shutil.which("dsh")
    if which:
        candidates.append(Path(which))
    if installation_ref is not None:
        root = Path(installation_ref)
        if root.is_file():
            root = root.parent
        candidates.extend(
            [
                root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd",
                root / "resources" / "runtime" / "cli" / "bin" / "dsh.exe",
                root / "dsh.cmd",
                root / "dsh.exe",
            ]
        )
    for exe in _candidate_desktop_exes():
        if exe.is_file():
            candidates.append(exe.parent / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd")
    return first_existing(candidates)


def _product_version_for(exe: Path) -> str:
    for entry in uninstall_display_entries(name_substr="DeepSeek Harness"):
        icon_exe = exe_from_display_icon(entry.get("displayIcon", ""))
        if icon_exe is not None:
            try:
                if icon_exe.resolve() == exe.resolve():
                    return entry.get("displayVersion") or "unknown"
            except OSError:
                pass
        loc = entry.get("installLocation") or ""
        if loc:
            try:
                if exe.resolve().is_relative_to(Path(loc).resolve()):
                    return entry.get("displayVersion") or "unknown"
            except (OSError, ValueError):
                pass
    return read_text_if_exists(exe.parent / "version") or "unknown"


def _probe_dsh_help(dsh_bin: Path) -> dict[str, Any]:
    """Passive `--help` only — does not start headless/sdk work or read secrets."""
    try:
        completed = subprocess.run(
            [str(dsh_bin), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": f"dsh_help_failed:{type(exc).__name__}"}
    text = (completed.stdout or "") + (completed.stderr or "")
    ok = "dsh" in text.casefold() and completed.returncode in {0, -1, 1}
    # Exit -1 observed on Windows help pager; still treat recognizable help as ok.
    if "Usage: dsh" in text or "boot a DeepSeek Harness profile" in text:
        ok = True
    return {
        "ok": ok,
        "detail": "dsh_help_ok" if ok else f"dsh_help_exit_{completed.returncode}",
        "returncode": completed.returncode,
    }


class DeepseekHarnessAgentAdapter:
    adapter_id = ADAPTER_ID
    adapter_version = ADAPTER_VERSION

    def discover(self, environment: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if not windows_native_envs(environment):
            return found

        seen: set[str] = set()
        for exe in _candidate_desktop_exes():
            try:
                if not exe.is_file():
                    continue
                key = str(exe.resolve())
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            notes = ["desktop_exe_present", "no_session_started", "no_secret_read"]
            dsh_cli = resolve_dsh_cli(exe)
            if dsh_cli is not None:
                notes.append(f"dsh_cli:{dsh_cli}")
            else:
                notes.append("dsh_cli_absent")
            if _shared_dsh_home().is_dir():
                notes.append("shared_dsh_home_present_not_used_for_automation")
            found.append(
                {
                    "productId": PRODUCT_ID,
                    "productVersion": _product_version_for(exe),
                    "environmentId": environment,
                    "locationRef": str(exe),
                    "authStatus": "unknown",
                    "notes": notes,
                }
            )

        which = shutil.which("dsh")
        if which and which not in seen:
            found.append(
                {
                    "productId": PRODUCT_ID,
                    "productVersion": "unknown",
                    "environmentId": environment,
                    "locationRef": which,
                    "authStatus": "unknown",
                    "notes": ["which:dsh", "no_session_started"],
                }
            )
        return found

    def inspect(self, installation_ref: str) -> dict[str, Any]:
        path = Path(installation_ref)
        if not path.exists():
            return failed("installation path not found")
        dsh_cli = resolve_dsh_cli(path)
        extras: dict[str, Any] = {
            "installationRef": installation_ref,
            "loggedIn": None,
            "driveSurface": "deepseek_harness",
            "dshCli": str(dsh_cli) if dsh_cli else None,
            "sharedDshHomeRefused": str(_shared_dsh_home()),
        }
        detail = "path_exists"
        if dsh_cli is not None:
            probe = _probe_dsh_help(dsh_cli)
            extras["dshHelpProbe"] = probe
            detail = (
                "path_exists;dsh_cli_help_ok"
                if probe.get("ok")
                else "path_exists;dsh_cli_help_failed"
            )
            status: Literal["supported", "unknown"] = "supported" if probe.get("ok") else "unknown"
            return outcome(status, detail=detail, **extras)
        return outcome(
            "supported",
            detail="path_exists;dsh_cli_absent",
            **extras,
        )

    def probe_authentication(self, *, installation_ref: str) -> dict[str, Any]:
        """Presence-only credential probe — never returns secret material."""
        _ = installation_ref
        key = os.environ.get("DEEPSEEK_API_KEY")
        if key and key.strip():
            return {
                "status": "authenticated",
                "detail": "DEEPSEEK_API_KEY present in process environment",
                "evidenceRefs": ["env:DEEPSEEK_API_KEY_present"],
            }
        # Shared desktop credentials are not auto-bound into isolated automation homes.
        shared_creds = _shared_dsh_home() / ".credentials.yaml"
        if shared_creds.is_file():
            return {
                "status": "unauthenticated",
                "detail": (
                    "desktop credentials file exists under shared ~/.dsh but is not bound; "
                    "export DEEPSEEK_API_KEY for isolated headless automation"
                ),
                "evidenceRefs": ["shared_dsh_credentials_present_unbound"],
            }
        return {
            "status": "unauthenticated",
            "detail": "no DEEPSEEK_API_KEY in environment",
            "evidenceRefs": ["env:DEEPSEEK_API_KEY_absent"],
        }

    def validate_capabilities(self, profile_id: str) -> AdapterCapabilityMatrix:
        _ = profile_id
        caps = {
            "inspect": "supported",
            "validate": "supported",
            "createSession": "supported",
            "submitTask": "supported",
            # Product capability required by rules planner role_writer.
            "write_files": "supported",
            "read_files": "supported",
            "events": "supported",
            "message": "unsupported",
            "approval": "unsupported",
            "requestStop": "supported",
            "inspectExecution": "supported",
            "resumeOrHandoff": "unsupported",
            "close": "supported",
            "workspaceBinding": "supported",
            "stopConfirmation": "supported",
            "approvalRoundtrip": "unsupported",
        }
        return AdapterCapabilityMatrix(
            product_id=PRODUCT_ID,
            product_version="unknown",
            adapter_id=self.adapter_id,
            adapter_version=self.adapter_version,
            environment="windows_native",
            checked_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            capabilities=caps,  # type: ignore[arg-type]
            limits={
                "requiresIsolatedDshHome": True,
                "refusesSharedDshHome": True,
                "driveSurface": "headless_json",
                "nativeApproval": "permission_mode_mapping_unevidenced",
                "noPrivateSessionAttach": True,
                "credential": "DEEPSEEK_API_KEY_or_desktop_credentials_service",
            },
            evidence_refs=[
                "passive_uninstall_and_path_probe",
                "isolated_dsh_home_headless_json_session",
            ],
        )

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        installation = context.get("installationRef") or context.get("locationRef")
        dsh_cli = resolve_dsh_cli(installation) if installation else resolve_dsh_cli()
        if dsh_cli is None:
            return unknown("dsh CLI not located under install or PATH")
        workspace_root = context.get("workspaceRoot") or context.get("workspace_root")
        if not workspace_root:
            return unknown("workspaceRoot required for DeepSeek Harness session binding")
        cwd = Path(str(workspace_root))
        if not cwd.is_dir():
            return failed("workspaceRoot must be an existing directory")
        try:
            dsh_home = resolve_isolated_home(
                {
                    **context,
                    "workspaceRoot": str(cwd),
                    "operationId": operation_id,
                    "profileId": profile_id,
                }
            )
            bootstrap_headless_profile(dsh_bin=dsh_cli, dsh_home=dsh_home)
            # Probe allocates a native session id; missing API key still yields session JSON.
            result = run_headless(
                dsh_bin=dsh_cli,
                dsh_home=dsh_home,
                cwd=cwd,
                task="__agentforge_session_probe__",
                timeout_sec=float(context.get("timeoutSec") or 120),
            )
        except DshRuntimeError as exc:
            if exc.code == "shared_dsh_home_refused":
                return unknown(exc.message)
            return failed(f"{exc.code}: {exc.message}")

        if not result.session_id:
            return failed(
                f"headless produced no sessionId; error={result.error_code or result.stderr[:200]}"
            )

        meta = {
            "sessionRef": result.session_id,
            "workspaceId": workspace_id,
            "cwd": str(cwd.resolve()),
            "dshHome": str(dsh_home),
            "dshCli": str(dsh_cli),
            "profileId": profile_id,
            "operationId": operation_id,
            "running": False,
            "lastErrorCode": result.error_code,
            "lastErrorMessage": result.error_message,
            "events": result.events,
        }
        _SESSIONS[result.session_id] = meta
        _persist_session(result.session_id, meta)
        return succeeded(
            (
                "headless session allocated"
                if not result.error_code
                else f"headless session allocated with {result.error_code}"
            ),
            sessionRef=result.session_id,
            workspaceId=workspace_id,
            cwd=str(cwd.resolve()),
            productId=PRODUCT_ID,
            dshHome=str(dsh_home),
            nativeErrorCode=result.error_code,
            nativeErrorMessage=result.error_message,
        )

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        meta = _load_session(session_ref)
        if meta is None:
            return unknown("unknown sessionRef; create_session first in this process")
        task = (
            payload.get("text")
            or payload.get("prompt")
            or payload.get("task")
            or payload.get("message")
        )
        if not task:
            return failed("submitTask payload requires text/prompt/task")
        dsh_cli = Path(str(meta["dshCli"]))
        dsh_home = Path(str(meta["dshHome"]))
        cwd = Path(str(meta["cwd"]))
        timeout = float(payload.get("timeoutSec") or 300)
        try:
            from agentforge.adapters.process_supervisor import (
                ExecutionSpec,
                ProcessSupervisorError,
            )

            supervisor = _supervisor()
            record = supervisor.start(
                ExecutionSpec(
                    operation_id=str(meta.get("operationId") or f"dsh_{_safe_ref(session_ref)}"),
                    workspace_id=str(meta.get("workspaceId") or "ws_unknown"),
                    workspace_root=cwd,
                    argv=build_headless_command(
                        dsh_bin=dsh_cli, task=str(task), session_id=session_ref
                    ),
                    session_ref=session_ref,
                    env=headless_env(dsh_home=dsh_home),
                    timeout_sec=timeout,
                    cwd=cwd,
                )
            )
            meta["executionRef"] = record.execution_id
            meta["supervisorPid"] = os.getpid()
            meta["running"] = True
            _persist_session(session_ref, meta)
            collected = supervisor.wait_for_exit(record.execution_id, timeout_sec=timeout)
            if collected.get("timedOut"):
                meta["running"] = False
                _persist_session(session_ref, meta)
                return failed(f"headless_timeout: headless exceeded {timeout}s")
            if collected.get("stdoutTruncated") or collected.get("stderrTruncated"):
                meta["running"] = False
                _persist_session(session_ref, meta)
                return failed(
                    "protocol_stdout_truncated: supervised capture truncated; "
                    "refusing to parse incomplete DSH protocol output as success"
                )
            result = parse_headless_result(
                exit_code=int(collected.get("exitCode") or 0),
                stdout=str(collected.get("stdout") or ""),
                stderr=str(collected.get("stderr") or ""),
            )
        except (ProcessSupervisorError, DshRuntimeError) as exc:
            meta["running"] = False
            _persist_session(session_ref, meta)
            code = getattr(exc, "code", "failed")
            message = getattr(exc, "message", str(exc))
            return failed(f"{code}: {message}")
        meta["running"] = False
        meta["lastErrorCode"] = result.error_code
        meta["lastErrorMessage"] = result.error_message
        meta["events"] = result.events
        _persist_session(session_ref, meta)
        if result.error_code:
            return operation_outcome(
                "failed",
                detail=result.error_message or result.error_code,
                sessionRef=session_ref,
                errorCode=result.error_code,
                finalText=result.final_text,
                events=result.events,
            )
        return succeeded(
            "headless task completed",
            sessionRef=session_ref,
            finalText=result.final_text,
            events=result.events,
        )

    def poll_events(self, *, session_ref: str, cursor: str | None = None) -> list[dict[str, Any]]:
        _ = cursor
        meta = _load_session(session_ref)
        if meta is None:
            return [unknown("unknown sessionRef")]
        return list(meta.get("events") or [])

    def deliver_message(self, *, session_ref: str, message: dict[str, Any]) -> dict[str, Any]:
        # Headless one-shot path: messages are submitted as tasks.
        return self.submit_task(session_ref=session_ref, payload=message)

    def respond_approval(
        self,
        *,
        session_ref: str,
        native_request_id: str,
        decision: str,
        semantic: str | None = None,
        mapped_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _ = (session_ref, native_request_id, decision, semantic, mapped_options)
        return unsupported(
            "DeepSeek Harness approval/permission round-trip not evidenced; "
            "platform ledger may mark mapping_unsupported"
        )

    def request_stop(self, *, session_ref: str, operation_id: str) -> dict[str, Any]:
        _ = operation_id
        meta = _load_session(session_ref)
        if meta is None:
            return unknown("unknown sessionRef")
        exec_ref = meta.get("executionRef")
        if isinstance(exec_ref, str) and exec_ref:
            from agentforge.adapters.process_supervisor import ProcessSupervisorError

            try:
                facts = _supervisor().request_stop(exec_ref)
            except ProcessSupervisorError as exc:
                return unknown(f"{exc.code}: {exc.message}")
            meta["running"] = bool(facts.running)
            _persist_session(session_ref, meta)
            if facts.running is False and facts.writes_quiesced is True:
                return succeeded("supervised stop confirmed", sessionRef=session_ref)
            return unknown(facts.detail or "supervised stop incomplete")
        if meta.get("running"):
            return unknown("live headless cancel not evidenced; wait for process exit")
        return succeeded("headless already exited", sessionRef=session_ref)

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]:
        meta = _load_session(session_ref)
        if meta is None:
            return unknown("unknown sessionRef")
        running = meta.get("running")
        running_bool = running if isinstance(running, bool) else None
        exec_ref = meta.get("executionRef")
        children: bool | None = None
        writes: bool | None = None
        support = "unknown"
        detail = "no_process_supervisor_evidence"
        if isinstance(exec_ref, str) and exec_ref:
            facts = _supervisor().inspect(exec_ref)
            running_bool = facts.running
            children = facts.children_running
            writes = facts.writes_quiesced
            support = facts.support
            detail = facts.detail
        return {
            "status": support if support != "supported" else "succeeded",
            "support": support,
            "running": running_bool,
            "childrenRunning": children,
            "writesQuiesced": writes,
            "sessionRef": session_ref,
            "workspaceId": meta.get("workspaceId"),
            "cwd": meta.get("cwd"),
            "lastErrorCode": meta.get("lastErrorCode"),
            "detail": detail,
        }

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        _ = (session_ref, context)
        # --resume / session_id alone is not evidence of full product recovery.
        return unsupported(
            "product session resume not evidenced for DeepSeek Harness headless; "
            "platform may hand off to a new attempt"
        )

    def close_session(self, *, session_ref: str) -> dict[str, Any]:
        meta = _SESSIONS.pop(session_ref, None)
        if meta is None:
            meta = _load_session(session_ref)
        path = _session_dir() / f"{_safe_ref(session_ref)}.json"
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
        if meta is None:
            return unknown("unknown sessionRef")
        return succeeded("session binding closed", sessionRef=session_ref)
