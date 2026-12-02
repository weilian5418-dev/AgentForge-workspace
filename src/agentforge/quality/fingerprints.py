"""Candidate fingerprint assembly (D20-02)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agentforge.contracts.operations import CompatibilityVector
from agentforge.operations.compatibility import capture_version_vector


def hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_schema_set(schema_dir: Path) -> str | None:
    if not schema_dir.is_dir():
        return None
    files = sorted(p for p in schema_dir.rglob("*.json") if p.is_file())
    h = hashlib.sha256()
    for path in files:
        rel = path.relative_to(schema_dir).as_posix().encode()
        h.update(rel)
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def capture_candidate_vector(
    *,
    package_version: str = "0.1.0",
) -> CompatibilityVector:
    return capture_version_vector(package_version=package_version)


def fingerprint_payload(
    *,
    source_commit: str | None,
    source_dirty: bool,
    source_archive_hash: str | None,
    wheel_sha256: str | None,
    lockfile_hash: str | None,
    schema_set_hash: str | None,
    compatibility: CompatibilityVector | None,
    scope_hash: str,
    policy_version: str,
    product_evidence: dict[str, str],
    suite_hash: str | None,
) -> dict[str, Any]:
    return {
        "sourceCommit": source_commit,
        "sourceDirty": source_dirty,
        "sourceArchiveHash": source_archive_hash,
        "wheelSha256": wheel_sha256,
        "lockfileHash": lockfile_hash,
        "schemaSetHash": schema_set_hash,
        "compatibility": None
        if compatibility is None
        else compatibility.model_dump(mode="json", by_alias=True),
        "scopeHash": scope_hash,
        "policyVersion": policy_version,
        "productEvidence": product_evidence,
        "suiteHash": suite_hash,
    }


def fingerprint_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
