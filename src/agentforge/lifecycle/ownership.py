"""Platform ownership proofs — path name alone is not ownership (D18-15)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class OwnedResource:
    resource_kind: str
    resource_id: str
    object_hash: str | None = None
    absolute_root: str | None = None
    owner_proof: str = "platform_registry"
    auto_gc: bool = False
    detail: str | None = None


# Categories that must never enter automatic GC candidates.
NEVER_AUTO_GC = frozenset(
    {
        "user_repo",
        "raw_input",
        "template_source",
        "native_private_session",
        "credential_dir",
        "backup_snapshot",
    }
)


def enumerate_owned_resources(
    *,
    state_dir: Path,
    registered: list[OwnedResource] | None = None,
) -> list[OwnedResource]:
    """Only explicitly registered platform resources are owned."""
    owned = list(registered or [])
    # Platform state dir objects are candidates for *derived* cleanup only when registered.
    evidence = state_dir / "evidence_exports"
    if evidence.is_dir():
        owned.append(
            OwnedResource(
                resource_kind="object",
                resource_id="evidence_exports_root",
                absolute_root=str(evidence.resolve()),
                owner_proof="state_dir_evidence_exports",
                auto_gc=False,
                detail="exports may be pinned; preview only unless protocol allows",
            )
        )
    return owned


def assert_platform_root(path: Path, *, allowed_roots: list[Path]) -> Path:
    resolved = path.resolve()
    if resolved.is_symlink():
        raise PermissionError("symlink target rejected for lifecycle delete")
    for root in allowed_roots:
        try:
            resolved.relative_to(root.resolve())
            return resolved
        except ValueError:
            continue
    raise PermissionError("path outside platform ownership roots")


def classify_suspected_orphan(path: Path, *, owned: list[OwnedResource]) -> dict[str, Any]:
    """Unregistered paths are suspected_orphan for review — never auto-deleted."""
    abs_path = str(path.resolve())
    for item in owned:
        if item.absolute_root and abs_path.startswith(item.absolute_root):
            return {"path": abs_path, "status": "owned", "ownerProof": item.owner_proof}
    return {
        "path": abs_path,
        "status": "suspected_orphan",
        "ownerProof": None,
        "detail": "not registered — do not delete",
    }
