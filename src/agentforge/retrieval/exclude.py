"""Path / MIME / secret exclusion for indexing (D14-05)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

SECRET_POLICY_VERSION = "secret-policy-v1"

# Hard-deny basename patterns (case-insensitive). Values never logged.
_DENY_BASENAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        ".env.staging",
        "credentials.json",
        "credentials.xml",
        "service-account.json",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "secrets.yaml",
        "secrets.yml",
        "secrets.json",
        "secret.key",
        "private.key",
        "keystore.jks",
        "dump.sql",
        "backup.sql",
    }
)

_DENY_SUFFIXES = (
    ".pem",
    ".p12",
    ".pfx",
    ".key",
    ".kdbx",
    ".asc",
)

_DENY_DIR_PARTS = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        "secrets",
        "private_keys",
        "credentials",
    }
)

# Bounded secret heuristics — match presence only; never return matched text.
_SECRET_PATTERNS: tuple[re.Pattern[bytes], ...] = (
    re.compile(rb"(?i)-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(rb"(?i)AKIA[0-9A-Z]{16}"),
    re.compile(rb"(?i)gh[pousr]_[A-Za-z0-9_]{20,}"),
    re.compile(rb"(?i)xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(rb"(?i)(api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*\S{8,}"),
)

MAX_INDEX_FILE_BYTES = 2 * 1024 * 1024
BINARY_NUL_SAMPLE = 8192


@dataclass(frozen=True)
class ExclusionDecision:
    excluded: bool
    reason_code: str | None
    secret_policy_version: str = SECRET_POLICY_VERSION
    allow_example_env: bool = False


def _basename(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name


def classify_file(
    relative_path: str,
    *,
    size: int | None = None,
    media_type: str | None = None,
    content: bytes | None = None,
    allow_example_env: bool = False,
) -> ExclusionDecision:
    path = relative_path.replace("\\", "/")
    parts = PurePosixPath(path).parts
    if ".." in parts or path.startswith("/") or PurePosixPath(path).is_absolute():
        return ExclusionDecision(True, "unsafe_path")

    folded_parts = {p.casefold() for p in parts[:-1]}
    if folded_parts & {d.casefold() for d in _DENY_DIR_PARTS}:
        return ExclusionDecision(True, "secret_path_denied")

    name = _basename(path)
    name_cf = name.casefold()
    if name_cf in {n.casefold() for n in _DENY_BASENAMES}:
        if allow_example_env and name_cf == ".env.example":
            pass
        else:
            return ExclusionDecision(True, "secret_basename_denied")

    # .env.example is allowlisted only with explicit flag + later content scan.
    if name_cf.startswith(".env") and name_cf != ".env.example":
        return ExclusionDecision(True, "env_file_denied")
    if name_cf == ".env.example" and not allow_example_env:
        return ExclusionDecision(True, "env_example_requires_explicit_allow")

    for suffix in _DENY_SUFFIXES:
        if name_cf.endswith(suffix):
            return ExclusionDecision(True, "secret_suffix_denied")

    if size is not None and size > MAX_INDEX_FILE_BYTES:
        return ExclusionDecision(True, "file_too_large")

    if media_type and media_type.casefold().startswith("application/x-msdownload"):
        return ExclusionDecision(True, "binary_media_type")

    if content is not None:
        sample = content[:BINARY_NUL_SAMPLE]
        if b"\x00" in sample:
            return ExclusionDecision(True, "binary_nul")
        for pattern in _SECRET_PATTERNS:
            if pattern.search(content):
                # Do not include match text in reason.
                return ExclusionDecision(True, "secret_content_denied")

    return ExclusionDecision(False, None, allow_example_env=allow_example_env)


def apply_index_exclusion(
    relative_path: str,
    *,
    size: int | None = None,
    media_type: str | None = None,
    content: bytes | None = None,
    allow_example_env: bool = False,
) -> ExclusionDecision:
    return classify_file(
        relative_path,
        size=size,
        media_type=media_type,
        content=content,
        allow_example_env=allow_example_env,
    )
