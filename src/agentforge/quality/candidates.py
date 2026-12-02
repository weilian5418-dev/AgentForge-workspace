"""Freeze and verify release candidates (D20-02)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.contracts.quality import CandidateFingerprint, ReleaseScope
from agentforge.operations.packaging import build_dependency_inventory
from agentforge.operations.releases import ReleaseError, assert_wheel_hash
from agentforge.quality.fingerprints import (
    capture_candidate_vector,
    fingerprint_hash,
    fingerprint_payload,
    hash_file,
    hash_schema_set,
)


class CandidateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def verify_candidate_artifacts(
    *,
    wheel_path: Path | None = None,
    expected_wheel_sha256: str | None = None,
    object_refs: list[str] | None = None,
    object_store: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    wheel_sha: str | None = None
    if wheel_path is not None:
        if not wheel_path.is_file():
            errors.append(f"wheel_missing:{wheel_path}")
        elif expected_wheel_sha256:
            try:
                wheel_sha = assert_wheel_hash(
                    path=wheel_path, expected_sha256=expected_wheel_sha256
                )
            except ReleaseError as exc:
                errors.append(f"wheel_hash:{exc.message}")
        else:
            wheel_sha = hash_file(wheel_path)
    for ref in object_refs or []:
        if object_store is None:
            errors.append(f"object_ref_unverified:{ref[:16]}")
            continue
        path = object_store / ref
        if not path.is_file():
            errors.append(f"object_ref_missing:{ref[:16]}")
    return {"ok": len(errors) == 0, "errors": errors, "wheelSha256": wheel_sha}


def freeze_candidate(
    *,
    scope: ReleaseScope,
    policy_version: str = "gate-policy-v1",
    source_commit: str | None = None,
    source_dirty: bool = False,
    source_archive_hash: str | None = None,
    wheel_path: Path | None = None,
    expected_wheel_sha256: str | None = None,
    schema_dir: Path | None = None,
    product_evidence: dict[str, str] | None = None,
    suite_hash: str | None = None,
    object_refs: list[str] | None = None,
    object_store: Path | None = None,
) -> CandidateFingerprint:
    if source_dirty and not source_archive_hash:
        raise CandidateError(
            "dirty_without_archive",
            "dirty working tree requires full sourceArchiveHash",
        )
    verified = verify_candidate_artifacts(
        wheel_path=wheel_path,
        expected_wheel_sha256=expected_wheel_sha256,
        object_refs=object_refs,
        object_store=object_store,
    )
    if not verified["ok"]:
        raise CandidateError("artifact_unverified", ";".join(verified["errors"]))

    inventory = build_dependency_inventory()
    vector = capture_candidate_vector()
    schema_hash = hash_schema_set(schema_dir) if schema_dir else None
    payload = fingerprint_payload(
        source_commit=source_commit,
        source_dirty=source_dirty,
        source_archive_hash=source_archive_hash,
        wheel_sha256=verified.get("wheelSha256"),
        lockfile_hash=inventory.get("lockfileHash"),
        schema_set_hash=schema_hash,
        compatibility=vector,
        scope_hash=scope.scope_hash,
        policy_version=policy_version,
        product_evidence=product_evidence or {},
        suite_hash=suite_hash,
    )
    return CandidateFingerprint(
        candidate_id="cand_" + uuid.uuid4().hex,
        fingerprint_hash=fingerprint_hash(payload),
        source_commit=source_commit,
        source_dirty=source_dirty,
        source_archive_hash=source_archive_hash,
        wheel_sha256=verified.get("wheelSha256"),
        lockfile_hash=inventory.get("lockfileHash"),
        schema_set_hash=schema_hash,
        compatibility=vector,
        scope_hash=scope.scope_hash,
        policy_version=policy_version,
        product_evidence=product_evidence or {},
        suite_hash=suite_hash,
        frozen_at=_now(),
    )
