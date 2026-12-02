"""Owned-process supervision for adapter runtimes (interview batch 3).

Principles (see runtime/ownership.py):
- PID alone does not prove ownership.
- Never kill by image/process name.
- Missing evidence stays unknown — never invent childrenRunning=false.
- Windows prefers Job Objects; POSIX uses a process-group best-effort and
  documents that breakaway children are not strongly contained.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

SupervisorKind = Literal["job_object", "process_group", "degraded"]
ObservationSupport = Literal["supported", "partial", "unknown", "unsupported"]

_SUPERVISORS: dict[str, ProcessSupervisor] = {}
_SUPERVISORS_LOCK = threading.Lock()


def get_process_supervisor(store_dir: Path) -> ProcessSupervisor:
    """Process-local singleton per store directory.

    Live Job/Popen handles live only in-process. Creating a new supervisor for
    the same store drops those handles and makes inspect/stop unconfirmable.
    Cross-worker callers still rely on durable JSON + honest unknown when the
    owning worker is gone.
    """
    key = str(Path(store_dir).expanduser().resolve())
    with _SUPERVISORS_LOCK:
        existing = _SUPERVISORS.get(key)
        if existing is not None:
            return existing
        created = ProcessSupervisor(Path(key))
        _SUPERVISORS[key] = created
        return created


def reset_process_supervisors_for_tests() -> None:
    with _SUPERVISORS_LOCK:
        _SUPERVISORS.clear()


class ProcessSupervisorError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ExecutionSpec:
    operation_id: str
    workspace_id: str
    workspace_root: Path
    argv: list[str]
    session_ref: str | None = None
    instance_id: str | None = None
    attempt_id: str | None = None
    generation: int | None = None
    env: dict[str, str] | None = None
    timeout_sec: float | None = None
    cwd: Path | None = None
    # Protocol capture budget (not display logs). Truncation must fail closed.
    max_capture_bytes: int = 2_000_000


@dataclass
class ExecutionRecord:
    execution_id: str
    operation_id: str
    workspace_id: str
    workspace_root: str
    session_ref: str | None
    instance_id: str | None
    attempt_id: str | None
    generation: int | None
    argv: list[str]
    pid: int
    create_time: float
    supervisor_kind: SupervisorKind
    job_handle_token: int | None = None
    pgid: int | None = None
    started_at: str = ""
    exit_code: int | None = None
    stopped_at: str | None = None
    stop_reason: str | None = None
    ownership_token: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Process that holds live Job/Popen handles. Stop/inspect from elsewhere must
    # route here (or report owner_elsewhere) — in-process singleton is not enough.
    supervisor_pid: int | None = None
    supervisor_kind_note: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ExecutionRecord:
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})


@dataclass(frozen=True)
class InspectFacts:
    observed_at: datetime
    running: bool | None
    children_running: bool | None
    writes_quiesced: bool | None
    support: ObservationSupport
    detail: str
    pid: int | None
    create_time: float | None
    supervisor_kind: SupervisorKind
    exit_code: int | None = None


class ProcessSupervisor:
    """Start/inspect/stop owned executions with durable identity binding."""

    def __init__(self, store_dir: Path) -> None:
        self.store_dir = store_dir
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self._live: dict[str, dict[str, Any]] = {}

    def _path(self, execution_id: str) -> Path:
        return self.store_dir / f"{execution_id}.json"

    def _save(self, record: ExecutionRecord) -> None:
        path = self._path(record.execution_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record.to_json(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _load(self, execution_id: str) -> ExecutionRecord | None:
        path = self._path(execution_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        return ExecutionRecord.from_json(data)

    def start(self, spec: ExecutionSpec) -> ExecutionRecord:
        if not spec.argv:
            raise ProcessSupervisorError("invalid_spec", "argv is required")
        root = (spec.cwd or spec.workspace_root).resolve()
        if not root.is_dir():
            raise ProcessSupervisorError("workspace_missing", f"cwd missing: {root}")
        if not str(root).startswith(str(spec.workspace_root.resolve())):
            raise ProcessSupervisorError(
                "workspace_mismatch", "execution cwd escapes bound workspace"
            )

        execution_id = f"pex_{uuid.uuid4().hex[:16]}"
        env = os.environ.copy()
        if spec.env:
            env.update(spec.env)

        if sys.platform == "win32":
            record, handle = _start_windows_job(
                execution_id=execution_id,
                spec=spec,
                cwd=root,
                env=env,
            )
            self._live[execution_id] = {"process": handle["process"], "job": handle.get("job")}
        else:
            record, handle = _start_posix_group(
                execution_id=execution_id,
                spec=spec,
                cwd=root,
                env=env,
            )
            self._live[execution_id] = {"process": handle["process"]}

        record.supervisor_pid = os.getpid()
        record.supervisor_kind_note = "local_live_handles"
        self._save(record)
        # Drain pipes immediately so large protocol/output cannot stall the child.
        self._ensure_stream_readers(execution_id, max_bytes=max(1024, int(spec.max_capture_bytes)))
        return record

    def _ensure_stream_readers(self, execution_ref: str, *, max_bytes: int) -> None:
        live = self._live.get(execution_ref)
        if live is None or live.get("readers_started"):
            return
        process: subprocess.Popen[bytes] | None = live.get("process")
        if process is None:
            return
        live["stdout_buf"] = bytearray()
        live["stderr_buf"] = bytearray()
        live["stdout_overflow"] = False
        live["stderr_overflow"] = False

        def _reader(stream: Any, buf_key: str, overflow_key: str) -> None:
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    buf: bytearray = live[buf_key]
                    if len(buf) < max_bytes:
                        room = max_bytes - len(buf)
                        buf.extend(chunk[:room])
                        if len(chunk) > room:
                            live[overflow_key] = True
                    else:
                        live[overflow_key] = True
            except Exception:  # noqa: BLE001
                return

        threads = (
            threading.Thread(
                target=_reader,
                args=(process.stdout, "stdout_buf", "stdout_overflow"),
                daemon=True,
            ),
            threading.Thread(
                target=_reader,
                args=(process.stderr, "stderr_buf", "stderr_overflow"),
                daemon=True,
            ),
        )
        live["reader_threads"] = threads
        live["readers_started"] = True
        for thread in threads:
            thread.start()

    def _join_stream_readers(self, execution_ref: str, *, timeout_sec: float = 2.0) -> None:
        live = self._live.get(execution_ref) or {}
        threads = live.get("reader_threads") or ()
        for thread in threads:
            thread.join(timeout=timeout_sec)

    def inspect(self, execution_ref: str) -> InspectFacts:
        record = self._load(execution_ref)
        if record is None:
            return InspectFacts(
                observed_at=datetime.now(UTC),
                running=None,
                children_running=None,
                writes_quiesced=None,
                support="unknown",
                detail="execution_ref_not_found",
                pid=None,
                create_time=None,
                supervisor_kind="degraded",
            )

        live = self._live.get(execution_ref)
        process: subprocess.Popen[bytes] | None = None
        if live is not None:
            process = live.get("process")

        # Live handles are process-local. Another worker must not invent stop proofs.
        if live is None and record.supervisor_pid and record.supervisor_pid != os.getpid():
            owner_alive = _supervisor_pid_alive(record.supervisor_pid)
            if owner_alive is True:
                return InspectFacts(
                    observed_at=datetime.now(UTC),
                    running=None,
                    children_running=None,
                    writes_quiesced=None,
                    support="unknown",
                    detail="owned_by_other_supervisor_process",
                    pid=record.pid,
                    create_time=record.create_time,
                    supervisor_kind=record.supervisor_kind,
                    exit_code=record.exit_code,
                )

        # Capture natural exit before classifying quiescence.
        if process is not None and process.poll() is not None and record.exit_code is None:
            record.exit_code = int(process.returncode)
            record.stopped_at = datetime.now(UTC).isoformat()
            if record.stop_reason is None:
                record.stop_reason = "exited"
            self._save(record)

        # Identity check: PID reuse protection via create_time when available.
        alive, identity_ok, child_unknown = _probe_alive(record, process)
        if not identity_ok and alive is not False:
            return InspectFacts(
                observed_at=datetime.now(UTC),
                running=None,
                children_running=None,
                writes_quiesced=None,
                support="unknown",
                detail="pid_identity_mismatch_or_unreadable",
                pid=record.pid,
                create_time=record.create_time,
                supervisor_kind=record.supervisor_kind,
                exit_code=record.exit_code,
            )

        if record.exit_code is not None and alive is False:
            # Parent exit alone is not proof the owned scope is empty.
            children: bool | None = None
            writes: bool | None = None
            support: ObservationSupport = "unknown"
            detail = "exit_recorded"
            if record.supervisor_kind == "job_object":
                job_handle = live.get("job") if live else None
                if job_handle is not None:
                    has_procs = _windows_job_has_processes(job_handle)
                    if has_procs is True:
                        children, writes = True, False
                        support, detail = "supported", "job_still_has_processes"
                    elif has_procs is False:
                        children, writes = False, True
                        support, detail = "supported", "job_empty_after_exit"
                    else:
                        support, detail = "partial", "job_inventory_unreadable"
                else:
                    support, detail = "unknown", "exit_recorded_job_handle_missing"
            elif record.supervisor_kind == "process_group":
                support, detail = "partial", "exit_recorded_process_group"
            return InspectFacts(
                observed_at=datetime.now(UTC),
                running=False,
                children_running=children,
                writes_quiesced=writes,
                support=support,
                detail=detail,
                pid=record.pid,
                create_time=record.create_time,
                supervisor_kind=record.supervisor_kind,
                exit_code=record.exit_code,
            )

        if alive is True:
            children_running: bool | None
            if record.supervisor_kind == "job_object" and live and live.get("job") is not None:
                children_running = _windows_job_has_processes(live["job"])
                support = "supported" if children_running is not None else "partial"
            elif record.supervisor_kind == "process_group":
                children_running = None  # cannot prove no breakaways
                support = "partial"
            else:
                children_running = None
                support = "unknown"
            return InspectFacts(
                observed_at=datetime.now(UTC),
                running=True,
                children_running=children_running,
                writes_quiesced=False if children_running is True else None,
                support=support,
                detail="process_alive",
                pid=record.pid,
                create_time=record.create_time,
                supervisor_kind=record.supervisor_kind,
            )

        # Alive unknown
        return InspectFacts(
            observed_at=datetime.now(UTC),
            running=None,
            children_running=None,
            writes_quiesced=None,
            support="unknown",
            detail=child_unknown or "alive_unreadable",
            pid=record.pid,
            create_time=record.create_time,
            supervisor_kind=record.supervisor_kind,
            exit_code=record.exit_code,
        )

    def request_stop(self, execution_ref: str) -> InspectFacts:
        record = self._load(execution_ref)
        if record is None:
            raise ProcessSupervisorError("not_found", "execution_ref not found")

        if (
            execution_ref not in self._live
            and record.supervisor_pid
            and record.supervisor_pid != os.getpid()
        ):
            if _supervisor_pid_alive(record.supervisor_pid) is True:
                raise ProcessSupervisorError(
                    "owner_elsewhere",
                    "execution is owned by another supervisor process; "
                    "route stop/inspect to that worker (single sticky control worker required)",
                )

        facts = self.inspect(execution_ref)
        if facts.support == "unknown" and facts.detail == "owned_by_other_supervisor_process":
            raise ProcessSupervisorError(
                "owner_elsewhere",
                "execution is owned by another supervisor process; "
                "route stop/inspect to that worker (single sticky control worker required)",
            )
        if facts.support == "unknown" and facts.detail.startswith("pid_identity"):
            raise ProcessSupervisorError(
                "identity_mismatch", "refusing stop: process identity could not be verified"
            )

        live = self._live.get(execution_ref) or {}
        process: subprocess.Popen[bytes] | None = live.get("process")
        job = live.get("job")

        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass

        # Always clear the owned scope: Job Object / process-group, not parent alone.
        if sys.platform == "win32" and job is not None:
            still = _windows_job_has_processes(job)
            if still is not False:
                _windows_terminate_job(job)
        elif record.pgid is not None and sys.platform != "win32":
            try:
                os.killpg(record.pgid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(0.2)
            try:
                os.killpg(record.pgid, signal.SIGKILL)
            except OSError:
                pass

        if process is not None and process.poll() is not None:
            record.exit_code = int(process.returncode)
            record.stopped_at = datetime.now(UTC).isoformat()
            record.stop_reason = "request_stop"
            self._save(record)
        elif record.exit_code is None:
            # Parent handle gone but stop was requested — record intent; inspect
            # must still verify job emptiness before writes_quiesced=True.
            record.stopped_at = datetime.now(UTC).isoformat()
            record.stop_reason = "request_stop"
            self._save(record)

        return self.inspect(execution_ref)

    def wait_for_exit(
        self,
        execution_ref: str,
        *,
        timeout_sec: float | None = None,
        max_bytes: int = 64_000,
    ) -> dict[str, Any]:
        """Wait for a previously started execution while continuously draining pipes."""
        record = self._load(execution_ref)
        if record is None:
            raise ProcessSupervisorError("not_found", "execution_ref not found")
        self._ensure_stream_readers(execution_ref, max_bytes=max_bytes)
        deadline = time.time() + float(timeout_sec if timeout_sec is not None else 3600.0)
        timed_out = False
        while time.time() < deadline:
            facts = self.inspect(execution_ref)
            if facts.running is False:
                break
            time.sleep(0.05)
        else:
            timed_out = True
            self.request_stop(execution_ref)
            # Allow stop + readers to settle briefly.
            settle_deadline = time.time() + 2.0
            while time.time() < settle_deadline:
                if self.inspect(execution_ref).running is False:
                    break
                time.sleep(0.05)
        self._join_stream_readers(execution_ref)
        result = self.collect_result(execution_ref, max_bytes=max_bytes)
        result["executionId"] = execution_ref
        result["timedOut"] = timed_out
        return result

    def run_to_completion(
        self, spec: ExecutionSpec, *, timeout_sec: float | None = None, max_bytes: int = 64_000
    ) -> dict[str, Any]:
        """Start then wait. Prefer explicit start + wait_for_exit so callers can
        persist executionRef before blocking.
        """
        record = self.start(spec)
        limit = timeout_sec if timeout_sec is not None else spec.timeout_sec
        return self.wait_for_exit(
            record.execution_id,
            timeout_sec=limit,
            max_bytes=max_bytes,
        )

    def collect_result(self, execution_ref: str, *, max_bytes: int = 64_000) -> dict[str, Any]:
        record = self._load(execution_ref)
        if record is None:
            raise ProcessSupervisorError("not_found", "execution_ref not found")
        live = self._live.get(execution_ref) or {}
        process: subprocess.Popen[bytes] | None = live.get("process")
        stdout = b""
        stderr = b""
        if live.get("stdout_buf") is not None:
            stdout = bytes(live["stdout_buf"])[:max_bytes]
            stderr = bytes(live.get("stderr_buf") or b"")[:max_bytes]
        elif process is not None:
            # Readers missing (legacy path): best-effort non-blocking communicate.
            try:
                out, err = process.communicate(timeout=0.1)
                stdout = (out or b"")[:max_bytes]
                stderr = (err or b"")[:max_bytes]
            except subprocess.TimeoutExpired:
                pass
        if process is not None and process.poll() is not None and record.exit_code is None:
            record.exit_code = int(process.returncode)
            record.stopped_at = datetime.now(UTC).isoformat()
            self._save(record)
        return {
            "executionId": record.execution_id,
            "exitCode": record.exit_code,
            "stdout": stdout.decode("utf-8", "replace"),
            "stderr": stderr.decode("utf-8", "replace"),
            "pid": record.pid,
            "supervisorKind": record.supervisor_kind,
            "stdoutTruncated": bool(live.get("stdout_overflow")),
            "stderrTruncated": bool(live.get("stderr_overflow")),
        }

    def reconcile(self, execution_ref: str) -> InspectFacts:
        """After restart: reload binding and re-probe; never invent success."""
        # Drop in-memory handles; identity must come from durable record + OS probe.
        self._live.pop(execution_ref, None)
        return self.inspect(execution_ref)


def _start_windows_job(
    *,
    execution_id: str,
    spec: ExecutionSpec,
    cwd: Path,
    env: dict[str, str],
) -> tuple[ExecutionRecord, dict[str, Any]]:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CREATE_SUSPENDED = 0x00000004
    CREATE_BREAKAWAY_FROM_JOB = 0x01000000
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectExtendedLimitInformation = 9

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        # Degraded: start without job.
        process = subprocess.Popen(  # noqa: S603
            spec.argv,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        create_time = time.time()
        record = ExecutionRecord(
            execution_id=execution_id,
            operation_id=spec.operation_id,
            workspace_id=spec.workspace_id,
            workspace_root=str(spec.workspace_root.resolve()),
            session_ref=spec.session_ref,
            instance_id=spec.instance_id,
            attempt_id=spec.attempt_id,
            generation=spec.generation,
            argv=list(spec.argv),
            pid=int(process.pid),
            create_time=create_time,
            supervisor_kind="degraded",
            started_at=datetime.now(UTC).isoformat(),
        )
        return record, {"process": process}

    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        kernel32.CloseHandle(job)
        raise ProcessSupervisorError("job_config_failed", "SetInformationJobObject failed")

    # Prefer suspended create so the process cannot break away before assignment.
    # Python subprocess does not expose CREATE_SUSPENDED cleanly on all versions;
    # fall back to immediate assign after Popen without BREAKAWAY.
    creationflags = 0
    # Explicitly avoid CREATE_BREAKAWAY_FROM_JOB.
    _ = CREATE_BREAKAWAY_FROM_JOB
    _ = CREATE_SUSPENDED
    process = subprocess.Popen(  # noqa: S603
        spec.argv,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    create_time = time.time()
    if not kernel32.AssignProcessToJobObject(job, int(process._handle)):  # type: ignore[attr-defined]
        process.kill()
        kernel32.CloseHandle(job)
        raise ProcessSupervisorError("job_assign_failed", "AssignProcessToJobObject failed")

    record = ExecutionRecord(
        execution_id=execution_id,
        operation_id=spec.operation_id,
        workspace_id=spec.workspace_id,
        workspace_root=str(spec.workspace_root.resolve()),
        session_ref=spec.session_ref,
        instance_id=spec.instance_id,
        attempt_id=spec.attempt_id,
        generation=spec.generation,
        argv=list(spec.argv),
        pid=int(process.pid),
        create_time=create_time,
        supervisor_kind="job_object",
        job_handle_token=int(job),
        started_at=datetime.now(UTC).isoformat(),
    )
    return record, {"process": process, "job": job}


def _start_posix_group(
    *,
    execution_id: str,
    spec: ExecutionSpec,
    cwd: Path,
    env: dict[str, str],
) -> tuple[ExecutionRecord, dict[str, Any]]:
    process = subprocess.Popen(  # noqa: S603
        spec.argv,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    create_time = time.time()
    pgid: int | None = None
    getpgid = getattr(os, "getpgid", None)
    if callable(getpgid):
        try:
            pgid = int(getpgid(process.pid))
        except OSError:
            pgid = None
    kind: SupervisorKind = "process_group" if pgid is not None else "degraded"
    record = ExecutionRecord(
        execution_id=execution_id,
        operation_id=spec.operation_id,
        workspace_id=spec.workspace_id,
        workspace_root=str(spec.workspace_root.resolve()),
        session_ref=spec.session_ref,
        instance_id=spec.instance_id,
        attempt_id=spec.attempt_id,
        generation=spec.generation,
        argv=list(spec.argv),
        pid=int(process.pid),
        create_time=create_time,
        supervisor_kind=kind,
        pgid=pgid,
        started_at=datetime.now(UTC).isoformat(),
    )
    return record, {"process": process}


def _probe_alive(
    record: ExecutionRecord,
    process: subprocess.Popen[bytes] | None,
) -> tuple[bool | None, bool, str | None]:
    """Return (alive, identity_ok, detail)."""
    if process is not None:
        if process.pid != record.pid:
            return None, False, "pid_identity_mismatch"
        code = process.poll()
        if code is None:
            return True, True, None
        return False, True, None

    # No live handle (reconcile after restart): best-effort PID liveness.
    if sys.platform == "win32":
        alive = _windows_pid_alive(record.pid)
        if alive is None:
            return None, False, "pid_probe_unreadable"
        # Without create_time verification from OS, identity is weak after restart.
        return alive, False if alive else True, "reconcile_without_handle"
    try:
        os.kill(record.pid, 0)
        return True, False, "reconcile_without_handle"
    except ProcessLookupError:
        return False, True, None
    except PermissionError:
        return None, False, "pid_probe_unreadable"


def _supervisor_pid_alive(pid: int) -> bool | None:
    """Whether the supervisor owner process is still running."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None


def _windows_pid_alive(pid: int) -> bool | None:
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err in {87, 0}:  # invalid parameter / gone
                return False
            return None
        exit_code = wintypes.DWORD()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        if not ok:
            return None
        return int(exit_code.value) == 259  # STILL_ACTIVE
    except Exception:  # noqa: BLE001
        return None


def _windows_job_has_processes(job: int) -> bool | None:
    """Return whether the Job still has active processes; None if unreadable."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        JobObjectBasicAccountingInformation = 1

        class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("TotalUserTime", ctypes.c_int64),
                ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64),
                ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wintypes.DWORD),
                ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD),
                ("TotalTerminatedProcesses", wintypes.DWORD),
            ]

        info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        ok = kernel32.QueryInformationJobObject(
            wintypes.HANDLE(job),
            JobObjectBasicAccountingInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
            None,
        )
        if not ok:
            return None
        return int(info.ActiveProcesses) > 0
    except Exception:  # noqa: BLE001
        return None


def _windows_terminate_job(job: int) -> None:
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateJobObject(job, 1)
    except Exception:  # noqa: BLE001
        return
