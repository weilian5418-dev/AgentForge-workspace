"""WorkBuddy desktop adapter (retained; T0 primary is Claude Code + DSH).

Drive surface: Local RPC (wbipc) against a running WorkBuddy desktop.
Desktop ticket exposes plugin pipes only (no agent submitTask). Does not attach
to existing private conversations. CodeBuddy CLI remains optional when present.
"""

from __future__ import annotations

import os
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.adapters.base import AdapterCapabilityMatrix
from agentforge.adapters.host_paths import (
    exe_from_display_icon,
    first_existing,
    read_text_if_exists,
    uninstall_display_entries,
    windows_native_envs,
)
from agentforge.adapters.results import failed, outcome, succeeded, unknown, unsupported
from agentforge.adapters.wbipc_client import (
    WbipcClient,
    WbipcError,
    connect_default,
    probe_wbipc_available,
)

ADAPTER_ID = "workbuddy_agent"
ADAPTER_VERSION = "0.2.1"
PRODUCT_ID = "workbuddy"

# Desktop ticket pipes evidenced via broker/ListPipes + GetPipe (not agent chat).
_WBIPC_PLUGIN_PIPES = ("wb.entitlement", "wb.request", "wb.wecom-a2a")

_SESSIONS: dict[str, dict[str, Any]] = {}


def _home() -> Path:
    return Path.home()


def _candidate_desktop_exes() -> list[Path]:
    env = os.environ.get("AGENTFORGE_WORKBUDDY_EXE")
    paths: list[Path] = []
    if env:
        paths.append(Path(env))
    paths.extend(
        [
            Path(r"D:\workbuddy\WorkBuddy.exe"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "WorkBuddy" / "WorkBuddy.exe",
            _home() / "AppData" / "Local" / "Programs" / "WorkBuddy" / "WorkBuddy.exe",
        ]
    )
    for entry in uninstall_display_entries(name_substr="WorkBuddy"):
        icon_exe = exe_from_display_icon(entry.get("displayIcon", ""))
        if icon_exe is not None:
            paths.append(icon_exe)
        loc = entry.get("installLocation") or ""
        if loc:
            paths.append(Path(loc) / "WorkBuddy.exe")
    return paths


def _editor_sdk_supervisor() -> Path | None:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    return first_existing(
        [
            Path(r"D:\workbuddy\resources\workbuddy-editor-sdk-supervisor.exe"),
            local / "CodeBuddyExtension" / "workbuddy-editor-sdk-supervisor.exe",
            local / "Programs" / "CodeBuddyExtension" / "workbuddy-editor-sdk-supervisor.exe",
        ]
    )


def _product_version_for(exe: Path) -> str:
    for entry in uninstall_display_entries(name_substr="WorkBuddy"):
        icon_exe = exe_from_display_icon(entry.get("displayIcon", ""))
        if icon_exe is not None and icon_exe.resolve() == exe.resolve():
            return entry.get("displayVersion") or "unknown"
        loc = entry.get("installLocation") or ""
        if loc:
            try:
                if exe.resolve().is_relative_to(Path(loc).resolve()):
                    return entry.get("displayVersion") or "unknown"
            except (OSError, ValueError):
                pass
    bundled = read_text_if_exists(exe.parent / "version")
    return bundled or "unknown"


class WorkbuddyAgentAdapter:
    adapter_id = ADAPTER_ID
    adapter_version = ADAPTER_VERSION

    def discover(self, environment: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if not windows_native_envs(environment):
            return found

        seen: set[str] = set()
        wbipc = probe_wbipc_available()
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
            notes = ["desktop_exe_present", "no_secret_read"]
            supervisor = _editor_sdk_supervisor()
            if supervisor is not None:
                notes.append("editor_sdk_supervisor_present")
            if wbipc.get("available"):
                notes.append("wbipc_endpoint_present")
            else:
                notes.append("wbipc_endpoint_absent")
            codebuddy = shutil.which("codebuddy")
            if codebuddy:
                notes.append(f"optional_codebuddy_cli:{codebuddy}")
            else:
                notes.append("codebuddy_cli_not_on_path")
            if (_home() / ".workbuddy").is_dir():
                notes.append("workbuddy_home_present")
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

        which_wb = shutil.which("workbuddy")
        if which_wb and which_wb not in seen:
            found.append(
                {
                    "productId": PRODUCT_ID,
                    "productVersion": "unknown",
                    "environmentId": environment,
                    "locationRef": which_wb,
                    "authStatus": "unknown",
                    "notes": ["which:workbuddy", "no_session_started"],
                }
            )
        return found

    def inspect(self, installation_ref: str) -> dict[str, Any]:
        path = Path(installation_ref)
        if not path.exists():
            return failed("installation path not found")
        wbipc = probe_wbipc_available()
        extras: dict[str, Any] = {
            "installationRef": installation_ref,
            "loggedIn": None,
            "driveSurface": "workbuddy_wbipc",
            "wbipc": {
                "available": bool(wbipc.get("available")),
                "endpointKind": wbipc.get("endpointKind"),
                "ticketPresent": bool(wbipc.get("ticketPresent")),
            },
            "editorSdkSupervisor": (
                str(s) if (s := _editor_sdk_supervisor()) is not None else None
            ),
        }
        if wbipc.get("available"):
            detail = "path_exists;wbipc_endpoint_present"
        else:
            detail = "path_exists;wbipc_endpoint_absent"
        return outcome("supported", detail=detail, **extras)

    def probe_authentication(self, *, installation_ref: str) -> dict[str, Any]:
        _ = installation_ref
        wbipc = probe_wbipc_available()
        refs = ["workbuddy_home_present"] if (_home() / ".workbuddy").is_dir() else []
        if wbipc.get("available") and wbipc.get("ticketPresent"):
            refs.append("wbipc_ticket_present")
            # Ticket proves the desktop issued an IPC secret; not a cloud API key.
            return {
                "status": "authenticated",
                "detail": "wbipc ticket present for running WorkBuddy desktop",
                "evidenceRefs": refs,
            }
        return {
            "status": "unknown",
            "detail": "WorkBuddy wbipc ticket not available; start desktop and retry",
            "evidenceRefs": refs or ["workbuddy_auth_unevidenced"],
        }

    def validate_capabilities(self, profile_id: str) -> AdapterCapabilityMatrix:
        _ = profile_id
        wbipc = probe_wbipc_available()
        session_support = "supported" if wbipc.get("available") else "unknown"
        caps = {
            "inspect": "supported",
            "validate": "supported",
            "createSession": session_support,
            # Ticket only exposes plugin pipes (http.fetch / subscription.check /
            # authorize); no agent conversation submit method on this surface.
            "submitTask": "unsupported",
            "events": "unsupported",
            "message": "unsupported",
            "approval": "unsupported",
            "requestStop": "supported" if wbipc.get("available") else "unknown",
            "inspectExecution": "supported" if wbipc.get("available") else "unknown",
            "resumeOrHandoff": "unsupported",
            "close": "supported" if wbipc.get("available") else "unknown",
            "workspaceBinding": "supported" if wbipc.get("available") else "unknown",
            "stopConfirmation": "supported" if wbipc.get("available") else "unknown",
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
                "driveSurface": "wbipc_protocol_1_named_pipe",
                "requiresRunningDesktop": True,
                "noPrivateConversationAttach": True,
                "ticketPipes": list(_WBIPC_PLUGIN_PIPES),
                "ticketPipeMethods": {
                    "wb.request": ["http.fetch"],
                    "wb.entitlement": ["subscription.check"],
                    "wb.wecom-a2a": ["authorize"],
                },
                "submitTaskMethods": "none_on_desktop_ticket",
                "nativeApproval": "platform_ledger_ready_product_roundtrip_unevidenced",
            },
            evidence_refs=[
                "wbipc_handshake_protocol_1",
                "broker_ListPipes_GetPipe_live",
                "passive_uninstall_and_path_probe",
            ],
        )

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        workspace_root = context.get("workspaceRoot") or context.get("workspace_root")
        if not workspace_root:
            return unknown("workspaceRoot required for WorkBuddy session binding")
        cwd = Path(str(workspace_root))
        if not cwd.is_dir():
            return failed("workspaceRoot must be an existing directory")
        try:
            client = connect_default(
                client_kind="agentforge",
                client_id=f"af-{operation_id[:16]}",
            )
        except WbipcError as exc:
            return unknown(f"wbipc connect failed: {exc.code}: {exc.message}")
        session = client.session
        if session is None:
            client.close()
            return failed("wbipc connect returned no session")
        pipe_map: dict[str, Any] = {}
        try:
            pipes = client.list_pipes()
            for pipe in pipes:
                try:
                    pipe_map[pipe] = client.get_pipe(pipe)
                except WbipcError as exc:
                    pipe_map[pipe] = {"error": exc.code}
        except WbipcError as exc:
            client.close()
            return unknown(f"wbipc broker pipe map failed: {exc.code}: {exc.message}")
        session_ref = session.connection_epoch or f"wbsess_{uuid.uuid4().hex[:16]}"
        _SESSIONS[session_ref] = {
            "sessionRef": session_ref,
            "workspaceId": workspace_id,
            "cwd": str(cwd.resolve()),
            "profileId": profile_id,
            "operationId": operation_id,
            "client": client,
            "pipes": list(pipes),
            "pipeMap": pipe_map,
            "protocol": session.protocol,
            "running": False,
        }
        return succeeded(
            (
                "wbipc protocol "
                f"{session.protocol} session ready; pipes={','.join(pipes) or 'none'}; "
                "plugin pipe surface only (no agent chat method)"
            ),
            sessionRef=session_ref,
            workspaceId=workspace_id,
            cwd=str(cwd.resolve()),
            productId=PRODUCT_ID,
            pipes=list(pipes),
            pipeMap=pipe_map,
            protocol=session.protocol,
        )

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        meta = _SESSIONS.get(session_ref)
        if meta is None:
            return unknown("unknown sessionRef; create_session first in this process")
        _ = payload
        pipe_map = meta.get("pipeMap") or {}
        # Evidenced methods on the desktop ticket — none are agent prompt submit.
        evidenced = {
            pipe: (info.get("methods") if isinstance(info, dict) else None)
            for pipe, info in pipe_map.items()
        }
        return unsupported(
            "WorkBuddy desktop wbipc has no agent submitTask method on issued pipes; "
            f"evidenced pipes={evidenced or list(_WBIPC_PLUGIN_PIPES)}"
        )

    def poll_events(self, *, session_ref: str, cursor: str | None = None) -> list[dict[str, Any]]:
        _ = cursor
        if session_ref not in _SESSIONS:
            return [unknown("unknown sessionRef")]
        return [unsupported("wbipc event subscription not mapped yet")]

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
            "WorkBuddy native approval round-trip not evidenced; "
            "platform ledger may mark mapping_unsupported"
        )

    def request_stop(self, *, session_ref: str, operation_id: str) -> dict[str, Any]:
        _ = operation_id
        meta = _SESSIONS.get(session_ref)
        if meta is None:
            return unknown("unknown sessionRef")
        if meta.get("running"):
            return unknown("live wbipc cancel not evidenced; wait for invoke exit")
        return succeeded("no in-flight wbipc invoke", sessionRef=session_ref)

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]:
        meta = _SESSIONS.get(session_ref)
        if meta is None:
            return unknown("unknown sessionRef")
        running = meta.get("running")
        running_bool = running if isinstance(running, bool) else None
        # WorkBuddy has no process-supervisor binding yet — do not invent quiescence.
        return {
            "status": "unknown",
            "support": "unknown",
            "running": running_bool,
            "childrenRunning": None,
            "writesQuiesced": None,
            "sessionRef": session_ref,
            "workspaceId": meta.get("workspaceId"),
            "cwd": meta.get("cwd"),
            "detail": "no_process_supervisor_evidence",
        }

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        _ = (session_ref, context)
        return unsupported("resume/handoff not claimed for WorkBuddy wbipc adapter")

    def close_session(self, *, session_ref: str) -> dict[str, Any]:
        meta = _SESSIONS.pop(session_ref, None)
        if meta is None:
            return unknown("unknown sessionRef")
        client: WbipcClient | None = meta.get("client")
        if client is not None:
            client.close()
        return succeeded("wbipc session closed", sessionRef=session_ref)
