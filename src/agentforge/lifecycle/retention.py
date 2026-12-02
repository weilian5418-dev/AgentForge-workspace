"""Retention policy helpers (D18-16)."""

from __future__ import annotations

from typing import Any

DEFAULT_POLICY_VERSION = "retention-v1"


def retention_policy(version: str = DEFAULT_POLICY_VERSION) -> dict[str, Any]:
    return {
        "policyVersion": version,
        "neverAutoGc": [
            "user_repo",
            "raw_input",
            "template_source",
            "native_private_session",
            "credential_dir",
            "backup_snapshot",
        ],
        "protectRunningOrUnknown": True,
        "requireCompleteReferenceCoverage": True,
        "forceBypassForbidden": True,
        "graceSecondsDefault": 3600,
        "note": "disk below 15% is not implicit delete authorization",
    }
