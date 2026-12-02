"""Fixed helper process for bounded template YAML parsing.

Invoked as ``python -m agentforge.templates.parse_worker``. Parent supervises
lifecycle, stdout/stderr budgets, and hard timeout. No DB/model credentials.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from typing import Any

from agentforge.templates.contracts import TemplateYamlError
from agentforge.templates.limits import DEFAULT_TEMPLATE_LIMITS, TemplateLimits
from agentforge.templates.yaml_codec import load_strict_document, read_bounded_bytes

_HELPER_LOCK = threading.Lock()


def _clean_env() -> dict[str, str]:
    """Minimal env for the helper — no inherited secrets beyond PATH/SYSTEMROOT."""
    allowed = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    env = {key: value for key, value in os.environ.items() if key in allowed}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _drain(
    pipe: Any, buf: bytearray, limit: int, state: dict[str, bool], lock: threading.Lock
) -> None:
    try:
        while True:
            chunk = pipe.read(4096)
            if not chunk:
                break
            with lock:
                if len(buf) + len(chunk) > limit:
                    state["truncated"] = True
                    buf.extend(chunk[: max(0, limit - len(buf))])
                    break
                buf.extend(chunk)
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def parse_in_helper(raw: bytes, limits: TemplateLimits | None = None) -> dict[str, Any]:
    """Parse YAML in a supervised helper process. At most one concurrent helper."""
    caps = limits or DEFAULT_TEMPLATE_LIMITS
    if len(raw) > caps.max_yaml_bytes:
        raise TemplateYamlError("yaml_too_large", "YAML exceeds byte limit")

    if not _HELPER_LOCK.acquire(blocking=False):
        raise TemplateYamlError("yaml_helper_busy", "Template parse helper is busy")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "agentforge.templates.parse_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_clean_env(),
            shell=False,
        )
    except OSError as exc:
        _HELPER_LOCK.release()
        raise TemplateYamlError("yaml_helper_spawn", "Failed to start parse helper") from exc

    stdout_buf = bytearray()
    stderr_buf = bytearray()
    state = {"truncated": False}
    lock = threading.Lock()
    try:
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        try:
            proc.stdin.write(raw)
            proc.stdin.close()
        except OSError as exc:
            raise TemplateYamlError(
                "yaml_helper_stdin", "Failed to write parse helper stdin"
            ) from exc

        t_out = threading.Thread(
            target=_drain,
            args=(proc.stdout, stdout_buf, caps.parse_helper_stdout_bytes, state, lock),
            daemon=True,
        )
        t_err = threading.Thread(
            target=_drain,
            args=(proc.stderr, stderr_buf, caps.parse_helper_stderr_bytes, state, lock),
            daemon=True,
        )
        t_out.start()
        t_err.start()
        try:
            proc.wait(timeout=caps.parse_helper_timeout_seconds)
        except subprocess.TimeoutExpired as exc:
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
            raise TemplateYamlError(
                "yaml_helper_timeout", "Template parse helper timed out"
            ) from exc

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        if state["truncated"]:
            raise TemplateYamlError("yaml_helper_output", "Template parse helper output truncated")
        if proc.returncode != 0:
            raise TemplateYamlError("yaml_helper_failed", "Template parse helper exited with error")
        try:
            payload = json.loads(bytes(stdout_buf).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TemplateYamlError("yaml_helper_output", "Helper returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            code = "yaml_parse_invalid"
            message = "Template parse helper rejected input"
            if isinstance(payload, dict):
                err = payload.get("error")
                if isinstance(err, dict):
                    if isinstance(err.get("code"), str):
                        code = err["code"]
                    if isinstance(err.get("message"), str):
                        message = err["message"][:512]
            raise TemplateYamlError(code, message)
        document = payload.get("document")
        if not isinstance(document, dict):
            raise TemplateYamlError("yaml_helper_output", "Helper returned no document mapping")
        return document
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        _HELPER_LOCK.release()


def _helper_main() -> int:
    caps = DEFAULT_TEMPLATE_LIMITS
    try:
        raw = read_bounded_bytes(sys.stdin.buffer, caps.max_yaml_bytes)
        document = load_strict_document(raw, caps)
        sys.stdout.write(json.dumps({"ok": True, "document": document}, ensure_ascii=False))
        sys.stdout.write("\n")
        return 0
    except TemplateYamlError as exc:
        sys.stdout.write(
            json.dumps(
                {"ok": False, "error": {"code": exc.code, "message": exc.message}},
                ensure_ascii=False,
            )
        )
        sys.stdout.write("\n")
        return 2
    except Exception:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error": {"code": "yaml_helper_failed", "message": "unexpected error"},
                },
                ensure_ascii=False,
            )
        )
        sys.stdout.write("\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(_helper_main())
