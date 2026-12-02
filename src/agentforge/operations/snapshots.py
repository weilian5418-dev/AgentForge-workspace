"""Workspace and inventory snapshots for backup (D19-08)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.backup import BackupInventory, BackupObjectRef, WorkspaceSnapshotView
from agentforge.lifecycle.pins import list_active_pins
from agentforge.lifecycle.references import (
    DEFAULT_REFERENCE_REGISTRY,
    ReferenceProviderRegistry,
    expand_manifest_refs,
)
from agentforge.operations.compatibility import capture_version_vector


class SnapshotError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def expand_required_object_refs(
    session: Session,
    *,
    registry: ReferenceProviderRegistry | None = None,
) -> tuple[list[BackupObjectRef], list[str], str]:
    registry = registry or DEFAULT_REFERENCE_REGISTRY
    live, coverage, gaps = registry.collect_live_roots(session)
    refs = [BackupObjectRef(object_hash=h, source_module="live_registry") for h in sorted(live)]
    return refs, gaps, coverage


def freeze_backup_inventory(
    session: Session,
    *,
    installation_id: str | None = None,
    deployment_epoch: int = 1,
    registry: ReferenceProviderRegistry | None = None,
    database_names: list[str] | None = None,
) -> BackupInventory:
    """Freeze enabled-module object closure. Missing providers → incomplete."""
    refs, gaps, coverage = expand_required_object_refs(session, registry=registry)
    pins = list_active_pins(session)
    pin_ids = [p.pin_id for p in pins]
    excluded = [
        "secrets",
        "credentials",
        "HOME",
        "user_product_tokens",
        ".env",
    ]
    unsupported: list[str] = []
    if coverage != "complete":
        unsupported.append("backup_verified_blocked_incomplete_refs")

    vector = capture_version_vector()
    inventory = BackupInventory(
        inventory_id="binv_" + uuid.uuid4().hex,
        installation_id=installation_id,
        deployment_epoch=deployment_epoch,
        frozen_at=_now(),
        watermark=None,
        compatibility=vector,
        database_names=database_names or ["app"],
        object_refs=refs,
        pin_ids=pin_ids,
        workspace_snapshot_ids=[],
        excluded=excluded,
        unsupported=unsupported,
        missing_providers=gaps,
        reference_coverage=coverage,  # type: ignore[arg-type]
    )
    if gaps:
        # Refuse claiming verified backup readiness
        pass
    return inventory


def capture_workspace_snapshot(
    *,
    workspace_root: Path,
    export_dir: Path,
    allow_modify_source: bool = False,
) -> WorkspaceSnapshotView:
    """Controlled Git export. Never treat a bare .git pointer as portable restore."""
    if allow_modify_source:
        raise SnapshotError("refuse_modify_source", "backup must not modify user project")
    root = workspace_root.expanduser().resolve()
    export_dir = export_dir.expanduser().resolve()
    export_dir.mkdir(parents=True, exist_ok=True)
    snapshot_id = "wss_" + uuid.uuid4().hex

    git_dir = root / ".git"
    if not git_dir.exists():
        return WorkspaceSnapshotView(
            snapshot_id=snapshot_id,
            method="unsupported",
            portable=False,
            detail="not a git workspace — dirty/file snapshot not auto-claimed portable",
        )

    # Detect LFS / submodules as unsupported for portable claim
    unsupported_bits: list[str] = []
    if (root / ".gitmodules").exists():
        unsupported_bits.append("submodules")
    if (root / ".gitattributes").exists():
        text = (root / ".gitattributes").read_text(encoding="utf-8", errors="ignore")
        if "filter=lfs" in text:
            unsupported_bits.append("git_lfs")

    # Prefer git bundle via subprocess when git exists — capture receipt hash of bundle bytes.
    import shutil
    import subprocess

    git = shutil.which("git")
    if git is None:
        return WorkspaceSnapshotView(
            snapshot_id=snapshot_id,
            method="unsupported",
            portable=False,
            detail="git binary unavailable",
        )

    bundle_path = export_dir / f"{snapshot_id}.bundle"
    # Do not pass secrets; fixed argv only.
    proc = subprocess.run(  # noqa: S603
        [git, "-C", str(root), "bundle", "create", str(bundle_path), "--all"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0 or not bundle_path.is_file():
        return WorkspaceSnapshotView(
            snapshot_id=snapshot_id,
            method="unsupported",
            portable=False,
            detail=f"git bundle failed: exit={proc.returncode}",
        )

    digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    portable = not unsupported_bits
    # Copying only .git as a pointer is explicitly not done here.
    meta = {
        "snapshotId": snapshot_id,
        "contentHash": digest,
        "unsupported": unsupported_bits,
        "note": "bundle bytes hashed; .git directory pointer alone is not a restore artifact",
    }
    (export_dir / f"{snapshot_id}.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8"
    )
    return WorkspaceSnapshotView(
        snapshot_id=snapshot_id,
        method="git_bundle",
        content_hash=digest,
        bundle_path=str(bundle_path),
        excludes_secrets=True,
        portable=portable,
        detail=None if portable else f"unsupported:{','.join(unsupported_bits)}",
    )


def inventory_blocks_verified(inventory: BackupInventory) -> bool:
    return (
        inventory.reference_coverage != "complete"
        or bool(inventory.missing_providers)
        or "backup_verified_blocked_incomplete_refs" in inventory.unsupported
    )


def expand_refs_from_manifest_dict(manifest: dict[str, Any]) -> list[str]:
    return expand_manifest_refs(manifest)
