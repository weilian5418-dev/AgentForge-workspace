"""Sanitize log/diagnostic payloads before any sink (D18-03)."""

from __future__ import annotations

import re
from typing import Any

from agentforge.contracts.observability import REDACTION_POLICY_VERSION

_MAX_STRING = 512
_MAX_DEPTH = 4

# Synthetic secret patterns — applied after length clip.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(api[_-]?key|token|password|secret|authorization)\s*[=:]\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._\-+=/]{8,}"),
    re.compile(r"(?i)sk-[a-z0-9]{16,}"),
    re.compile(r"(?i)ghp_[a-z0-9]{20,}"),
)

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "set-cookie",
        "private_key",
        "credential",
        "access_key",
    }
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class RedactionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def scrub_text(value: str, *, max_len: int = _MAX_STRING) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _ANSI_RE.sub("", text)
    text = _CTRL_RE.sub("", text)
    # Bearer / sk- patterns before key=value so "Authorization: Bearer xxx" is fully wiped.
    for pattern in _SECRET_PATTERNS[1:]:
        text = pattern.sub("[REDACTED]", text)
    text = _SECRET_PATTERNS[0].sub("[REDACTED]", text)
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def _scrub_value(value: Any, *, depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return "[TRUNCATED_DEPTH]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if key.lower().replace("-", "_") in _SENSITIVE_KEYS:
                out[key] = "[REDACTED]"
            else:
                out[key] = _scrub_value(v, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_scrub_value(v, depth=depth + 1) for v in value[:50]]
    return scrub_text(str(value))


def sanitize_log_event(event: dict[str, Any]) -> dict[str, Any]:
    """Redact before console / file / export — never keep raw then mask on download."""
    cleaned = _scrub_value(event, depth=0)
    if not isinstance(cleaned, dict):
        raise RedactionError("invalid_event", "log event must be an object")
    cleaned["redactionPolicyVersion"] = REDACTION_POLICY_VERSION
    # Drop body-like keys if present
    for banned in ("request", "response", "body", "headers", "env", "stderr", "prompt"):
        cleaned.pop(banned, None)
    return cleaned


def redact_diagnostic_capture(
    text: str,
    *,
    grant_allows_body: bool,
    max_bytes: int,
) -> str:
    if not grant_allows_body:
        return "[body_capture_denied]"
    raw = text.encode("utf-8")[:max_bytes].decode("utf-8", errors="replace")
    return scrub_text(raw, max_len=max_bytes)
