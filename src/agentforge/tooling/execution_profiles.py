"""Registered MCP stdio execution profiles — launch only when platform evidence exists."""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path


class ExecutionProfileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class StdioExecutionProfile:
    profile_id: str
    profile_version: int
    executable_path: str
    executable_sha256: str
    argv: tuple[str, ...]
    # Honest capability flags — Job Object alone must not set fully_sandboxed.
    platforms: frozenset[str]
    job_object_managed: bool
    restricted_token: bool
    network_blocked: bool
    filesystem_scoped: bool
    fully_sandboxed: bool
    notes: str


# No production stdio profile is registered as fully sandboxed on Windows yet.
# Profiles may be added when real ACL/Job/network evidence is verified.
REGISTERED_STDIO_PROFILES: dict[str, StdioExecutionProfile] = {}


def register_profile_for_tests(profile: StdioExecutionProfile) -> None:
    """Test helper — production code must not call this to invent sandbox evidence."""
    REGISTERED_STDIO_PROFILES[profile.profile_id] = profile


def clear_test_profiles() -> None:
    REGISTERED_STDIO_PROFILES.clear()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_execution_profile(
    *,
    profile_ref: str,
    profile_version: int,
    platform: str | None = None,
) -> StdioExecutionProfile:
    profile = REGISTERED_STDIO_PROFILES.get(profile_ref)
    if profile is None:
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            f"No registered stdio execution profile: {profile_ref}",
        )
    if profile.profile_version != profile_version:
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            "execution profile version mismatch",
        )
    plat = platform or sys.platform
    if plat not in profile.platforms:
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            f"Profile {profile_ref} unsupported on platform={plat}",
        )
    if not profile.fully_sandboxed:
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            "Profile is not fully_sandboxed; Job Object / ACL evidence incomplete",
        )
    if not (
        profile.job_object_managed
        and profile.restricted_token
        and profile.network_blocked
        and profile.filesystem_scoped
    ):
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            "Incomplete sandbox evidence flags on execution profile",
        )
    exe = Path(profile.executable_path)
    if not exe.is_file():
        raise ExecutionProfileError(
            "EXECUTION_PROFILE_UNAVAILABLE",
            "Registered executable path is missing",
        )
    actual = file_sha256(exe)
    if actual != profile.executable_sha256:
        raise ExecutionProfileError(
            "executable_hash_mismatch",
            "Executable digest does not match registered profile",
        )
    return profile
