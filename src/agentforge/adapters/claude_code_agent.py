"""Claude Code CLI adapter (T0 candidate).

Drive surface: non-interactive `claude -p --output-format json` with workspace
cwd binding. Does not enable bypassPermissions; approvalRoundtrip unsupported.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agentforge.adapters.base import AdapterCapabilityMatrix
from agentforge.adapters.claude_code_runtime import (
    build_print_command,
    parse_print_result,
    print_env,
    probe_auth_status,
    probe_version,
    resolve_claude_cli,
)
from agentforge.adapters.host_paths import windows_native_envs
from agentforge.adapters.results import (
    failed,
    operation_outcome,
    outcome,
    sent,
    succeeded,
    unknown,
    unsupported,
)

ADAPTER_ID = "claude_code_agent"
ADAPTER_VERSION = "0.1.0"
PRODUCT_ID = "claude_code"

_SESSIONS: dict[str, dict[str, Any]] = {}


def _state_root() -> Path:
    from agentforge.core.config import Settings

    return Settings().state_dir.expanduser().resolve()


def _safe_ref(session_ref: str) -> str:
    cleaned = "".join(ch for ch in session_ref if ch.isalnum() or ch in {"_", "-", "."})
    return cleaned or "session"


def _session_dir() -> Path:
    path = _state_root() / "claude_sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _supervisor() -> Any:
    from agentforge.adapters.process_supervisor import get_process_supervisor

    return get_process_supervisor(_state_root() / "executions")


def _persist_session(session_ref: str, meta: dict[str, Any]) -> None:
    safe = {"running": False, **{k: v for k, v in meta.items() if k != "events"}}
    # Events can be large; keep a short tail only.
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


def _task_text(payload: dict[str, Any]) -> str | None:
    """Accept top-level or nested task.assignment fields (objective/text/…)."""
    for key in ("text", "prompt", "task", "message", "objective"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    nested = payload.get("payload")
    if isinstance(nested, dict):
        for key in ("text", "prompt", "task", "message", "objective"):
            value = nested.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return None


def _ensure_session(session_ref: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return session meta from memory/disk, or rebuild from execution context."""
    meta = _load_session(session_ref)
    if meta is not None:
        return meta
    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    if not isinstance(context, dict):
        context = {}
    workspace_root = (
        context.get("workspaceRoot")
        or context.get("workspace_root")
        or payload.get("workspaceRoot")
    )
    if not workspace_root:
        return None
    cwd = Path(str(workspace_root))
    if not cwd.is_dir():
        return None
    installation = context.get("installationRef") or context.get("locationRef")
    claude_bin = resolve_claude_cli(installation) if installation else resolve_claude_cli()
    if claude_bin is None:
        return None

    permission_mode = str(
        payload.get("permissionMode")
        or context.get("permissionMode")
        or os.environ.get("AGENTFORGE_CLAUDE_PERMISSION_MODE")
        or "acceptEdits"
    )
    meta = {
        "sessionRef": session_ref,
        "nativeSessionId": context.get("nativeSessionId") or context.get("native_session_id"),
        "workspaceId": context.get("workspaceId") or context.get("workspace_id") or "",
        "cwd": str(cwd.resolve()),
        "claudeCli": str(claude_bin),
        "profileId": context.get("profileId") or context.get("profile_id") or "",
        "operationId": context.get("operationId") or payload.get("deliveryId") or "",
        "permissionMode": permission_mode,
        "running": False,
        "events": [],
        "rehydrated": True,
    }
    _SESSIONS[session_ref] = meta
    _persist_session(session_ref, meta)
    return meta


class ClaudeCodeAgentAdapter:
    adapter_id = ADAPTER_ID
    adapter_version = ADAPTER_VERSION

    def discover(self, environment: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        # WSL discovery requires in-distro probe; host PATH must not be relabeled as wsl.
        if environment == "wsl":
            return found
        if not windows_native_envs(environment) and environment not in {
            "windows_native",
            "windows",
        }:
            return found
        if environment not in {"windows_native", "windows"}:
            return found
        cli = resolve_claude_cli()
        if cli is None:
            return found
        version = probe_version(cli)
        notes = [
            "cli_present",
            "no_session_started",
            "no_secret_read",
            "drive:claude_print_json",
            "wsl_discovery_unsupported",
        ]
        if version.get("ok"):
            notes.append(f"version:{version.get('versionText') or 'ok'}")
        else:
            notes.append("version_probe_failed")
        found.append(
            {
                "productId": PRODUCT_ID,
                "productVersion": str(version.get("versionText") or "unknown"),
                "environmentId": environment,
                "locationRef": str(cli),
                "authStatus": "unknown",
                "notes": notes,
            }
        )
        return found

    def inspect(self, installation_ref: str) -> dict[str, Any]:
        path = Path(installation_ref)
        cli = resolve_claude_cli(path if path.exists() else None) or (
            path if path.exists() else None
        )
        if cli is None or not Path(cli).exists():
            return failed("claude CLI path not found")
        version = probe_version(Path(cli))
        extras: dict[str, Any] = {
            "installationRef": str(cli),
            "loggedIn": None,
            "driveSurface": "claude_code_print_json",
            "versionProbe": version,
        }
        status: Literal["supported", "unknown"] = "supported" if version.get("ok") else "unknown"
        detail = "cli_version_ok" if version.get("ok") else "cli_version_failed"
        return outcome(status, detail=detail, **extras)

    def probe_authentication(self, *, installation_ref: str) -> dict[str, Any]:
        cli = resolve_claude_cli(installation_ref) or resolve_claude_cli()
        if cli is None:
            return {
                "status": "unknown",
                "detail": "claude CLI not located",
                "evidenceRefs": ["claude_cli_absent"],
            }
        return probe_auth_status(cli)

    def validate_capabilities(self, profile_id: str) -> AdapterCapabilityMatrix:
        _ = profile_id
        cli = resolve_claude_cli()
        drive = "supported" if cli is not None else "unknown"
        caps = {
            "inspect": "supported",
            "validate": "supported",
            "createSession": drive,
            "submitTask": drive,
            # Product capability required by rules planner role_writer.
            "write_files": drive,
            "read_files": drive,
            "events": "supported" if cli is not None else "unknown",
            "message": "supported" if cli is not None else "unknown",
            "approval": "unsupported",
            "requestStop": "supported" if cli is not None else "unknown",
            "inspectExecution": "supported" if cli is not None else "unknown",
            "resumeOrHandoff": "unsupported",
            "close": "supported" if cli is not None else "unknown",
            "workspaceBinding": "supported" if cli is not None else "unknown",
            "stopConfirmation": "supported" if cli is not None else "unknown",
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
                "driveSurface": "claude_print_json",
                # acceptEdits: allow Write/Edit without interactive prompts (dontAsk denies them).
                "permissionModeDefault": "acceptEdits",
                "permissionPrompts": "none",
                "bypassPermissions": False,
                "nativeApproval": "platform_ledger_ready_product_roundtrip_unevidenced",
                "noPrivateSessionAttach": True,
                "credential": "ANTHROPIC_API_KEY_or_claude_auth_login",
            },
            evidence_refs=[
                "claude_cli_print_json",
                "claude_auth_status_probe",
            ],
        )

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        installation = context.get("installationRef") or context.get("locationRef")
        claude_bin = resolve_claude_cli(installation) if installation else resolve_claude_cli()
        if claude_bin is None:
            return unknown("claude CLI not located under install or PATH")
        workspace_root = context.get("workspaceRoot") or context.get("workspace_root")
        if not workspace_root:
            return unknown("workspaceRoot required for Claude Code session binding")
        cwd = Path(str(workspace_root))
        if not cwd.is_dir():
            return failed("workspaceRoot must be an existing directory")
        version = probe_version(claude_bin)
        if not version.get("ok"):
            return unknown(f"claude --version failed: {version.get('detail')}")
        # Bind first; native session id is allocated on first print/submit.
        session_ref = f"ccsess_{uuid.uuid4().hex[:16]}"
        permission_mode = str(
            context.get("permissionMode")
            or os.environ.get("AGENTFORGE_CLAUDE_PERMISSION_MODE")
            or "acceptEdits"
        )
        if permission_mode == "bypassPermissions":
            return unsupported(
                "bypassPermissions not enabled by AgentForge Claude adapter; "
                "use dontAsk/plan/acceptEdits"
            )
        meta: dict[str, Any] = {
            "sessionRef": session_ref,
            "nativeSessionId": None,
            "workspaceId": workspace_id,
            "cwd": str(cwd.resolve()),
            "claudeCli": str(claude_bin),
            "profileId": profile_id,
            "operationId": operation_id,
            "permissionMode": permission_mode,
            "running": False,
            "events": [],
        }
        _SESSIONS[session_ref] = meta
        _persist_session(session_ref, meta)
        return succeeded(
            "claude print session binding ready; native id on first submit",
            sessionRef=session_ref,
            workspaceId=workspace_id,
            cwd=str(cwd.resolve()),
            productId=PRODUCT_ID,
            claudeCli=str(claude_bin),
            versionText=version.get("versionText"),
        )

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        meta = _ensure_session(session_ref, payload)
        if meta is None:
            return unknown("unknown sessionRef; create_session first in this process")
        task = _task_text(payload)
        if not task:
            return failed("submitTask payload requires text/prompt/task/objective")
        claude_bin = Path(str(meta["claudeCli"]))
        cwd = Path(str(meta["cwd"]))
        native = meta.get("nativeSessionId")
        permission_mode = str(
            payload.get("permissionMode") or meta.get("permissionMode") or "acceptEdits"
        )
        if permission_mode == "bypassPermissions":
            return unsupported("bypassPermissions not enabled by AgentForge Claude adapter")
        timeout_sec = payload.get("timeoutSec")
        if timeout_sec is None and isinstance(payload.get("payload"), dict):
            timeout_sec = payload["payload"].get("timeoutSec")
        timeout = float(timeout_sec or 900)
        try:
            from agentforge.adapters.process_supervisor import (
                ExecutionSpec,
                ProcessSupervisorError,
            )

            supervisor = _supervisor()
            record = supervisor.start(
                ExecutionSpec(
                    operation_id=str(meta.get("operationId") or f"claude_{_safe_ref(session_ref)}"),
                    workspace_id=str(meta.get("workspaceId") or "ws_unknown"),
                    workspace_root=cwd,
                    argv=build_print_command(
                        claude_bin=claude_bin,
                        prompt=str(task),
                        session_id=str(native) if native else None,
                        permission_mode=permission_mode,
                    ),
                    session_ref=session_ref,
                    env=print_env(),
                    timeout_sec=timeout,
                    cwd=cwd,
                )
            )
            # Persist binding before wait so concurrent stop can target this run.
            meta["executionRef"] = record.execution_id
            meta["supervisorPid"] = os.getpid()
            meta["running"] = True
            _persist_session(session_ref, meta)
            collected = supervisor.wait_for_exit(record.execution_id, timeout_sec=timeout)
            if collected.get("timedOut"):
                meta["running"] = False
                _persist_session(session_ref, meta)
                return failed(f"timeout: claude -p timed out after {timeout}s")
            # Protocol JSON must be complete; truncated capture is not a success.
            if collected.get("stdoutTruncated") or collected.get("stderrTruncated"):
                meta["running"] = False
                _persist_session(session_ref, meta)
                return failed(
                    "protocol_stdout_truncated: supervised capture truncated; "
                    "refusing to parse incomplete Claude protocol output as success"
                )
            result = parse_print_result(
                exit_code=int(collected.get("exitCode") or 0),
                stdout=str(collected.get("stdout") or ""),
                stderr=str(collected.get("stderr") or ""),
            )
        except ProcessSupervisorError as exc:
            meta["running"] = False
            _persist_session(session_ref, meta)
            return failed(f"{exc.code}: {exc.message}")
        meta["running"] = False
        meta["events"] = result.events
        if result.session_id:
            meta["nativeSessionId"] = result.session_id
        _persist_session(session_ref, meta)
        receipt = str(meta.get("nativeSessionId") or session_ref)
        if result.is_error:
            return operation_outcome(
                "failed",
                detail=result.error_message or f"exit_{result.exit_code}",
                sessionRef=session_ref,
                nativeSessionId=meta.get("nativeSessionId"),
                receiptRef=receipt,
                finalText=result.final_text,
                events=result.events,
                exitCode=result.exit_code,
            )
        # Worker maps sent+receiptRef → transmission sent (sync claude -p completed).
        return sent(
            "claude -p completed",
            sessionRef=session_ref,
            nativeSessionId=meta.get("nativeSessionId"),
            receiptRef=receipt,
            finalText=result.final_text,
            events=result.events,
            exitCode=result.exit_code,
        )

    def poll_events(self, *, session_ref: str, cursor: str | None = None) -> list[dict[str, Any]]:
        _ = cursor
        meta = _SESSIONS.get(session_ref)
        if meta is None:
            return [unknown("unknown sessionRef")]
        return list(meta.get("events") or [])

    def deliver_message(self, *, session_ref: str, message: dict[str, Any]) -> dict[str, Any]:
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
            "Claude Code approval round-trip not mapped; "
            "adapter uses permission-mode dontAsk + permission-prompts none"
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
            return unknown("live claude -p cancel not evidenced; wait for process exit")
        return succeeded("claude -p already exited", sessionRef=session_ref)

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]:
        meta = _load_session(session_ref)
        if meta is None:
            return unknown("unknown sessionRef")
        # Memory/JSON "running" alone cannot prove children or write quiescence.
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
            "nativeSessionId": meta.get("nativeSessionId"),
            "workspaceId": meta.get("workspaceId"),
            "cwd": meta.get("cwd"),
            "detail": detail,
        }

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        _ = (session_ref, context)
        # --resume on submitTask is not full product-session recovery evidence.
        return unsupported(
            "product session resume not evidenced beyond claude -p --resume; "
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
        return succeeded("claude session binding closed", sessionRef=session_ref)
