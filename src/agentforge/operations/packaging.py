"""Reproducible release candidate inventory (D19-02)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agentforge.contracts.operations import (
    CompatibilityVector,
    ReleaseArtifact,
    ReleaseManifest,
)
from agentforge.operations.compatibility import capture_version_vector
from agentforge.operations.releases import ReleaseError, validate_release_manifest


def build_dependency_inventory(*, lockfile: Path | None = None) -> dict[str, Any]:
    """Inventory from locked files only — never pip install at runtime."""
    unknown: list[str] = []
    lock_hash = None
    if lockfile is None:
        candidate = Path("uv.lock")
        lockfile = candidate if candidate.is_file() else None
    if lockfile is None or not lockfile.is_file():
        unknown.append("uv.lock_missing")
    else:
        lock_hash = hashlib.sha256(lockfile.read_bytes()).hexdigest()
    return {
        "lockfile": str(lockfile) if lockfile else None,
        "lockfileHash": lock_hash,
        "unknown": unknown,
        "note": "inventory only; does not download or install packages",
    }


def verify_artifact_hashes(artifacts: list[ReleaseArtifact], *, root: Path) -> list[str]:
    errors: list[str] = []
    for art in artifacts:
        path = root / art.filename
        if not path.is_file():
            errors.append(f"missing:{art.filename}")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != art.sha256:
            errors.append(f"hash_mismatch:{art.filename}")
        # Reject embedding state/secrets by path inspection of archive names only
        lowered = art.filename.lower()
        if any(x in lowered for x in (".env", "credential", ".agentforge")):
            errors.append(f"forbidden_name:{art.filename}")
    return errors


def build_release_candidate(
    *,
    release_id: str,
    package_version: str,
    target_alembic_revision: str,
    artifacts: list[ReleaseArtifact],
    source_commit: str | None = None,
    source_dirty: bool = False,
    source_archive_hash: str | None = None,
    lockfile_hash: str | None = None,
    product_support: dict[str, str] | None = None,
) -> ReleaseManifest:
    """Assemble a candidate manifest — does not run untrusted build backends here."""
    vector = capture_version_vector(package_version=package_version)
    vector = CompatibilityVector(
        package_version=package_version,
        python_version=vector.python_version,
        platform=vector.platform,
        app_alembic_revision=target_alembic_revision,
        serde_version=vector.serde_version,
        deployment_epoch=vector.deployment_epoch,
    )
    manifest = ReleaseManifest(
        release_id=release_id,
        package_version=package_version,
        source_commit=source_commit,
        source_dirty=source_dirty,
        source_archive_hash=source_archive_hash,
        lockfile_hash=lockfile_hash,
        artifacts=artifacts,
        target_alembic_revision=target_alembic_revision,
        compatibility=vector,
        product_support=product_support or {},  # type: ignore[arg-type]
        contains_secrets=False,
        contains_state_dir=False,
    )
    return validate_release_manifest(manifest)


def write_manifest(path: Path, manifest: ReleaseManifest) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = manifest.model_dump(mode="json", by_alias=True)
    # Belt-and-suspenders: reject secret *values/keys*, not the containsSecrets flag name.
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    lowered = text.lower()
    for banned in ('"password"', '"api_token"', '"apitoken"', "begin private"):
        if banned in lowered:
            raise ReleaseError(
                "secret_in_manifest", f"refusing to write manifest containing {banned}"
            )
    if '"secret":' in lowered or '"secrets":' in lowered:
        raise ReleaseError(
            "secret_in_manifest", "refusing to write manifest containing secret payload keys"
        )
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)
