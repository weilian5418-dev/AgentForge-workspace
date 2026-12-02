"""Registered Runner operation profiles — no arbitrary shell/Docker entry (D05)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentforge.runner.paths import (
    RunnerPathError,
    ensure_parent_dirs,
    read_limited,
    resolve_under_workspace,
    write_limited,
)

MAX_SNIPPET_BYTES = 64_000
MAX_RENDER_BYTES = 256_000
MAX_COLLECT = 500


@dataclass(frozen=True)
class ProfileSpec:
    profile_id: str
    host_supported: bool
    docker_required: bool
    description: str
    writes: bool


PROFILES: dict[str, ProfileSpec] = {
    "prepare_dir": ProfileSpec(
        "prepare_dir",
        True,
        False,
        "Create relative directories under the platform workspace",
        True,
    ),
    "read_snippet": ProfileSpec(
        "read_snippet",
        True,
        False,
        "Read a bounded UTF-8/binary snippet from a relative path",
        False,
    ),
    "collect_candidates": ProfileSpec(
        "collect_candidates",
        True,
        False,
        "List relative files under a workspace subdir (no glob star-escape)",
        False,
    ),
    "run_approved_check": ProfileSpec(
        "run_approved_check",
        True,
        False,
        "Run a registered non-shell check (path_exists / file_sha256)",
        False,
    ),
    "render": ProfileSpec(
        "render",
        True,
        False,
        "Write bounded content to a relative path",
        True,
    ),
    "atomic_write": ProfileSpec(
        "atomic_write",
        True,
        False,
        "Atomic write with expectedOldHash/expectedAbsent preconditions",
        True,
    ),
    "close_task": ProfileSpec(
        "close_task",
        True,
        False,
        "Write stop evidence marker and close the runner operation",
        True,
    ),
    "run_in_container": ProfileSpec(
        "run_in_container",
        False,
        True,
        "Run ticket-authorized argv in a network-disabled Docker container",
        True,
    ),
}


def list_profiles() -> list[ProfileSpec]:
    return [PROFILES[k] for k in sorted(PROFILES)]


def get_profile(profile_id: str) -> ProfileSpec:
    spec = PROFILES.get(profile_id)
    if spec is None:
        raise KeyError(profile_id)
    return spec


def execute_profile(
    profile_id: str,
    *,
    workspace_root: Path,
    params: dict[str, Any],
) -> dict[str, Any]:
    spec = get_profile(profile_id)
    if not spec.host_supported and not spec.docker_required:
        return {
            "status": "blocked",
            "detail": "Execution profile is not supported on this host",
        }
    handler = _HANDLERS.get(profile_id)
    if handler is None:
        return {"status": "blocked", "detail": f"No host handler for {profile_id}"}
    return handler(workspace_root, params)


def _prepare_dir(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    rel = str(params.get("path") or "")
    target = resolve_under_workspace(root, rel)
    ensure_parent_dirs(target, root)
    target.mkdir(parents=True, exist_ok=True)
    if not target.is_dir():
        raise RunnerPathError("not_directory", "prepare_dir target is not a directory")
    # Re-validate after create (junction race).
    resolve_under_workspace(root, rel)
    return {"status": "succeeded", "path": rel, "created": True}


def _read_snippet(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    rel = str(params.get("path") or "")
    max_bytes = int(params.get("maxBytes") or MAX_SNIPPET_BYTES)
    max_bytes = min(max_bytes, MAX_SNIPPET_BYTES)
    path = resolve_under_workspace(root, rel)
    if not path.is_file():
        raise RunnerPathError("not_found", "Snippet path is not a file")
    data = read_limited(path, max_bytes=max_bytes)
    # Prefer text when utf-8; otherwise hex prefix.
    try:
        text = data.decode("utf-8")
        return {"status": "succeeded", "path": rel, "encoding": "utf-8", "content": text}
    except UnicodeDecodeError:
        return {
            "status": "succeeded",
            "path": rel,
            "encoding": "binary",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }


def _collect_candidates(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    rel = str(params.get("path") or ".")
    if rel in {".", ""}:
        base = root
        rel_out = ""
    else:
        base = resolve_under_workspace(root, rel)
        rel_out = rel
    if not base.is_dir():
        raise RunnerPathError("not_directory", "collect_candidates path is not a directory")
    items: list[str] = []
    for child in sorted(base.rglob("*")):
        if not child.is_file():
            continue
        # Skip symlinked files that escape.
        try:
            child.resolve(strict=False).relative_to(root)
        except ValueError:
            continue
        if child.is_symlink():
            continue
        rel_path = child.relative_to(root).as_posix()
        items.append(rel_path)
        if len(items) >= MAX_COLLECT:
            break
    return {
        "status": "succeeded",
        "path": rel_out or ".",
        "items": items,
        "truncated": len(items) >= MAX_COLLECT,
    }


def _run_approved_check(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    check = str(params.get("check") or "")
    if check == "path_exists":
        rel = str(params.get("path") or "")
        path = resolve_under_workspace(root, rel)
        return {"status": "succeeded", "check": check, "path": rel, "exists": path.exists()}
    if check == "file_sha256":
        rel = str(params.get("path") or "")
        expected = str(params.get("expectedSha256") or "")
        path = resolve_under_workspace(root, rel)
        if not path.is_file():
            return {"status": "failed", "check": check, "detail": "file not found"}
        digest = hashlib.sha256(read_limited(path, max_bytes=MAX_RENDER_BYTES)).hexdigest()
        ok = bool(expected) and digest == expected
        return {
            "status": "succeeded" if ok else "failed",
            "check": check,
            "path": rel,
            "sha256": digest,
            "matched": ok,
        }
    return {
        "status": "blocked",
        "detail": "check not in allow-list (path_exists|file_sha256); no shell entry",
    }


def _render(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    rel = str(params.get("path") or "")
    content = params.get("content")
    if not isinstance(content, str):
        raise RunnerPathError("invalid_params", "render requires string content")
    data = content.encode("utf-8")
    path = resolve_under_workspace(root, rel)
    ensure_parent_dirs(path, root)
    write_limited(path, data, max_bytes=MAX_RENDER_BYTES)
    # Post-write confinement check
    resolve_under_workspace(root, rel)
    return {
        "status": "succeeded",
        "path": rel,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _atomic_write(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    """Write via temp file + replace after expectedOldHash / expectedAbsent checks."""
    import os
    import tempfile

    rel = str(params.get("path") or "")
    content = params.get("content")
    if not isinstance(content, str):
        raise RunnerPathError("invalid_params", "atomic_write requires string content")
    expected_old = params.get("expectedOldHash")
    expected_absent = bool(params.get("expectedAbsent") or False)
    data = content.encode("utf-8")
    if len(data) > MAX_RENDER_BYTES:
        raise RunnerPathError("output_limit", f"Write exceeds max_bytes={MAX_RENDER_BYTES}")
    path = resolve_under_workspace(root, rel)
    ensure_parent_dirs(path, root)
    if path.exists() and path.is_symlink():
        raise RunnerPathError("symlink_escape", "Refusing to write through symlink target path")
    if expected_absent:
        if path.exists():
            return {
                "status": "failed",
                "errorCode": "STALE_INPUT",
                "detail": "expectedAbsent but path exists",
                "path": rel,
            }
    else:
        if not isinstance(expected_old, str) or len(expected_old) != 64:
            raise RunnerPathError(
                "invalid_params",
                "atomic_write requires expectedOldHash (64 hex) unless expectedAbsent",
            )
        if not path.is_file():
            return {
                "status": "failed",
                "errorCode": "STALE_INPUT",
                "detail": "expected existing file for expectedOldHash",
                "path": rel,
            }
        current = hashlib.sha256(read_limited(path, max_bytes=MAX_RENDER_BYTES)).hexdigest()
        if current != expected_old:
            return {
                "status": "failed",
                "errorCode": "STALE_INPUT",
                "detail": "file hash changed since authorization",
                "path": rel,
                "actualSha256": current,
                "expectedOldHash": expected_old,
            }
    fd, tmp_name = tempfile.mkstemp(prefix=".af_write_", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        # Re-check hash race before replace when updating existing file.
        if path.is_file() and isinstance(expected_old, str):
            current = hashlib.sha256(read_limited(path, max_bytes=MAX_RENDER_BYTES)).hexdigest()
            if current != expected_old:
                tmp_path.unlink(missing_ok=True)
                return {
                    "status": "failed",
                    "errorCode": "STALE_INPUT",
                    "detail": "file changed before atomic replace",
                    "path": rel,
                    "actualSha256": current,
                }
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    resolve_under_workspace(root, rel)
    actual = hashlib.sha256(data).hexdigest()
    return {
        "status": "succeeded",
        "path": rel,
        "bytesWritten": len(data),
        "actualContentHash": actual,
        "sha256": actual,
    }


def _close_task(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    evidence = {
        "reason": str(params.get("reason") or "close_task"),
        "stopped": True,
    }
    rel = str(params.get("evidencePath") or "_agentforge/stop_evidence.json")
    path = resolve_under_workspace(root, rel)
    ensure_parent_dirs(path, root)
    payload = json.dumps(evidence, sort_keys=True).encode("utf-8")
    write_limited(path, payload, max_bytes=MAX_SNIPPET_BYTES)
    return {"status": "succeeded", "evidencePath": rel, "evidence": evidence}


def container_runtime_available() -> tuple[bool, str]:
    """Probe the Docker daemon without changing host state.

    A Docker executable alone is insufficient: the daemon must answer a
    bounded ``docker info`` request before a ticket can claim container work.
    """

    docker = shutil.which("docker")
    if docker is None:
        return False, "docker executable not found"
    try:
        result = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env=_docker_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"docker daemon probe failed: {type(exc).__name__}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        return False, detail[-1][:300] if detail else "docker daemon unavailable"
    version = result.stdout.strip() or "unknown"
    return True, f"docker daemon available ({version})"


def validate_container_params(params: dict[str, Any]) -> dict[str, Any] | None:
    image = params.get("image")
    if not isinstance(image, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._/:\-]*@sha256:[a-fA-F0-9]{64}", image
    ):
        return {
            "status": "blocked",
            "errorCode": "image_digest_required",
            "detail": "Container image must be pinned by a complete @sha256 digest",
        }
    command = params.get("command")
    if (
        not isinstance(command, list)
        or not command
        or len(command) > 256
        or any(not isinstance(item, str) or not item or "\x00" in item for item in command)
    ):
        return {
            "status": "blocked",
            "errorCode": "invalid_command",
            "detail": "run_in_container requires a non-empty argv list of at most 256 strings",
        }
    if any(len(item) > 4096 for item in command):
        return {
            "status": "blocked",
            "errorCode": "command_too_large",
            "detail": "argv item too long",
        }
    for key, upper in (("timeoutSeconds", 900), ("maxOutputBytes", 1_000_000)):
        value = params.get(key)
        if value is not None and (type(value) is not int or not 1 <= value <= upper):
            return {"status": "blocked", "errorCode": "invalid_limits", "detail": f"Invalid {key}"}
    return None


def _docker_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE"}
    }


def _remove_container(docker: str, name: str) -> bool:
    try:
        result = subprocess.run(
            [docker, "rm", "--force", name],
            capture_output=True,
            timeout=10,
            check=False,
            env=_docker_env(),
        )
        # A failed removal cannot prove that a workspace writer has stopped.
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _run_in_container(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    """Execute a directly supplied argv under a fixed, non-networked policy.

    The image must be content-addressed (``name@sha256:<digest>``), and the
    command is passed as argv without a shell. Workspace access is confined to
    ``/workspace``; credentials and host environment variables are not passed.
    """

    invalid = validate_container_params(params)
    if invalid:
        return invalid
    available, detail = container_runtime_available()
    if not available:
        return {"status": "blocked", "errorCode": "container_unavailable", "detail": detail}
    image = params["image"]
    command = params["command"]
    timeout = params.get("timeoutSeconds", 120)
    output_limit = params.get("maxOutputBytes", 65536)
    docker = shutil.which("docker")
    assert docker is not None
    root = root.resolve()
    if not root.is_dir() or "," in str(root):
        return {"status": "blocked", "detail": "Invalid Docker workspace mount path"}
    name = f"agentforge-runner-{uuid.uuid4().hex}"
    args = [
        docker,
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--log-driver=none",
        "--network=none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=128",
        "--memory=512m",
        "--cpus=1",
        "--user=1000:1000",
        "--mount",
        f"type=bind,source={root},target=/workspace",
        "--workdir",
        "/workspace",
        "--entrypoint",
        command[0],
        image,
        *command[1:],
    ]
    # Spool output instead of capture_output (which allocates unbounded memory).
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=_docker_env()
            )
        except OSError:
            return {"status": "blocked", "errorCode": "docker_launch_failed"}
        deadline = time.monotonic() + timeout
        failure: str | None = None
        try:
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    failure = "container_timeout"
                    break
                if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > output_limit:
                    failure = "container_output_limit"
                    break
                time.sleep(0.05)
        except BaseException:
            _remove_container(docker, name)
            process.kill()
            process.wait(timeout=10)
            raise
        if failure:
            stopped = _remove_container(docker, name)
            process.kill()
            process.wait(timeout=10)
            return {
                "status": "failed" if stopped else "unknown",
                "errorCode": failure,
                "containerName": name,
                "cleanupConfirmed": stopped,
                "detail": "Container limit exceeded; cleanup attempted",
            }
        out.seek(0)
        err.seek(0)
        stdout = out.read(output_limit).decode("utf-8", "replace")
        stderr = err.read(output_limit).decode("utf-8", "replace")
        exceeded = os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > output_limit
    # Exit 125 means Docker failed, possibly after creating a container.
    if process.returncode == 125 and not _remove_container(docker, name):
        return {
            "status": "unknown",
            "errorCode": "container_start_uncertain",
            "containerName": name,
        }
    return {
        "status": "succeeded" if process.returncode == 0 and not exceeded else "failed",
        "exitCode": process.returncode,
        "outputTruncated": exceeded,
        "stdout": stdout,
        "stderr": stderr,
        "image": image,
        "network": "none",
        "workspaceMount": "/workspace",
    }


_HANDLERS: dict[str, Callable[[Path, dict[str, Any]], dict[str, Any]]] = {
    "prepare_dir": _prepare_dir,
    "read_snippet": _read_snippet,
    "collect_candidates": _collect_candidates,
    "run_approved_check": _run_approved_check,
    "render": _render,
    "atomic_write": _atomic_write,
    "close_task": _close_task,
    "run_in_container": _run_in_container,
}
