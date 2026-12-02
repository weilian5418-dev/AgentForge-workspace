"""Bounded ripgrep subprocess backend (D14-07; F14 deadline-aware IO)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

QUERY_PROFILE_VERSION = "literal-rg-v1"
DEFAULT_MAX_MATCHES = 50
DEFAULT_MAX_OUTPUT_BYTES = 1 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 5.0
SOFT_TIMEOUT_SECONDS = 2.0


class RgBackendError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RgMatch:
    internal_path: str
    path_bytes: bytes
    line_number: int | None
    absolute_offset: int | None
    line_text: str | None
    submatch_start: int | None
    submatch_end: int | None


@dataclass
class RgRunResult:
    matches: list[RgMatch] = field(default_factory=list)
    exit_code: int = 0
    truncated: bool = False
    timed_out: bool = False
    error_code: str | None = None
    bytes_read: int = 0
    query_profile_version: str = QUERY_PROFILE_VERSION


def resolve_rg_binary(explicit: str | Path | None = None) -> Path:
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise RgBackendError("rg_not_found", f"rg binary missing: {path}")
        return path.resolve()
    found = shutil.which("rg")
    if not found:
        raise RgBackendError("rg_not_found", "rg not on PATH")
    return Path(found).resolve()


def build_literal_argv(
    *,
    rg_path: Path,
    query: str,
    paths: list[Path],
    max_count: int = DEFAULT_MAX_MATCHES,
) -> list[str]:
    if not paths:
        raise RgBackendError("no_paths", "literal search requires approved internal paths")
    if max_count < 1 or max_count > 50:
        raise RgBackendError("max_count_invalid", "max_count must be 1..50")
    # Fixed shape — query after `--` so `--pre=...` is literal text only.
    return [
        str(rg_path),
        "--no-config",
        "--json",
        "--fixed-strings",
        "--case-sensitive",
        "--color",
        "never",
        "--threads",
        "1",
        "--max-count",
        str(max_count),
        "--",
        query,
        *[str(p) for p in paths],
    ]


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"RIPGREP_CONFIG_PATH"}}
    env["TERM"] = "dumb"
    return env


def parse_rg_json_line(line: bytes) -> RgMatch | None:
    if not line.strip():
        return None
    try:
        event = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if event.get("type") != "match":
        return None
    data = event.get("data") or {}
    path_obj = data.get("path") or {}
    path_text = path_obj.get("text")
    path_bytes = path_obj.get("bytes")
    if path_text is not None:
        internal = str(path_text)
        raw_path = internal.encode("utf-8")
    elif path_bytes is not None:
        raw_path = bytes.fromhex(path_bytes) if isinstance(path_bytes, str) else b""
        internal = raw_path.decode("utf-8", errors="replace")
    else:
        return None

    lines = data.get("lines") or {}
    line_text = lines.get("text")
    if line_text is None and lines.get("bytes"):
        line_text = None
    submatches = data.get("submatches") or []
    start = end = None
    if submatches:
        start = int(submatches[0].get("start", 0))
        end = int(submatches[0].get("end", 0))
    return RgMatch(
        internal_path=internal,
        path_bytes=raw_path,
        line_number=data.get("line_number"),
        absolute_offset=data.get("absolute_offset"),
        line_text=line_text if isinstance(line_text, str) else None,
        submatch_start=start,
        submatch_end=end,
    )


def parse_rg_json(
    stream: bytes, *, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES
) -> tuple[list[RgMatch], bool]:
    truncated = len(stream) > max_output_bytes
    blob = stream[:max_output_bytes]
    matches: list[RgMatch] = []
    for line in blob.splitlines():
        match = parse_rg_json_line(line)
        if match is not None:
            matches.append(match)
    return matches, truncated


def _drain_pipe(
    pipe: Any,
    sink: bytearray,
    *,
    limit: int,
    state: dict[str, bool],
    lock: threading.Lock,
) -> None:
    try:
        while True:
            block = pipe.read(65536)
            if not block:
                break
            with lock:
                if len(sink) >= limit:
                    state["truncated"] = True
                    continue
                remain = limit - len(sink)
                sink.extend(block[:remain])
                if len(block) > remain:
                    state["truncated"] = True
    except OSError:
        pass


def run_literal_query(
    *,
    query: str,
    paths: list[Path],
    rg_path: Path | None = None,
    max_count: int = DEFAULT_MAX_MATCHES,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> RgRunResult:
    binary = resolve_rg_binary(rg_path)
    argv = build_literal_argv(rg_path=binary, query=query, paths=paths, max_count=max_count)
    result = RgRunResult()
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_clean_env(),
            shell=False,
        )
    except OSError as exc:
        raise RgBackendError("rg_spawn_failed", str(exc)) from exc

    stdout_buf = bytearray()
    stderr_buf = bytearray()
    state = {"truncated": False}
    lock = threading.Lock()
    deadline = time.monotonic() + max(0.001, timeout_seconds)

    try:
        assert proc.stdout is not None and proc.stderr is not None
        t_out = threading.Thread(
            target=_drain_pipe,
            args=(proc.stdout, stdout_buf),
            kwargs={"limit": max_output_bytes, "state": state, "lock": lock},
            daemon=True,
        )
        t_err = threading.Thread(
            target=_drain_pipe,
            args=(proc.stderr, stderr_buf),
            kwargs={"limit": max_output_bytes, "state": state, "lock": lock},
            daemon=True,
        )
        t_out.start()
        t_err.start()

        timed_out = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            if state["truncated"]:
                break
            if proc.poll() is not None and not t_out.is_alive() and not t_err.is_alive():
                break
            time.sleep(min(0.02, remaining))

        if timed_out or state["truncated"]:
            try:
                proc.kill()
            except OSError:
                pass
            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
            if timed_out:
                result.timed_out = True
                result.error_code = "timeout"
                result.exit_code = -1
                result.bytes_read = len(stdout_buf)
                result.truncated = bool(state["truncated"])
                return result

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        try:
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            result.timed_out = True
            result.error_code = "timeout"
            result.exit_code = -1
            result.bytes_read = len(stdout_buf)
            return result

        result.exit_code = int(proc.returncode or 0)
        result.bytes_read = len(stdout_buf)
        matches, truncated = parse_rg_json(bytes(stdout_buf), max_output_bytes=max_output_bytes)
        result.matches = matches
        result.truncated = bool(state["truncated"]) or truncated
        if result.exit_code not in (0, 1) and not result.truncated:
            result.error_code = "rg_error"
        return result
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
