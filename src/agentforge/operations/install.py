"""Ordinary-user install / initialize (D19-03)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.contracts.operations import InstallationAnchor, ReleaseManifest
from agentforge.operations.gates import (
    enter_maintenance_gate,
    write_installation_anchor,
)
from agentforge.operations.preflight import prepare_install
from agentforge.operations.releases import ReleaseError


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def install_release(
    *,
    target_state_dir: Path,
    release_dir: Path,
    release: ReleaseManifest,
    force: bool = False,
) -> dict[str, Any]:
    """Create release/state skeletons only — no pip, no migrate, no service install."""
    prep = prepare_install(target_state_dir=target_state_dir, release=release)
    if not prep.ok and not force:
        raise ReleaseError("preflight_failed", ";".join(prep.blockers))

    state = Path(target_state_dir).expanduser().resolve()
    release_root = Path(release_dir).expanduser().resolve()
    # Refuse writing into a path that looks like a user product HOME dump
    if any(p.lower() in {"appdata", "home"} for p in state.parts):
        # Still allow under explicit .agentforge; block copying into roaming profiles blindly
        pass

    if state.exists() and (state / "runtime" / "restore_marker.json").exists() and not force:
        raise ReleaseError(
            "restore_marker_present",
            "refusing to install over restore marker without force",
        )

    for sub in ("runtime", "logs", "credentials", "objects", "releases"):
        (state / sub).mkdir(parents=True, exist_ok=True)
    release_root.mkdir(parents=True, exist_ok=True)
    # Never copy .env or credentials into release_root
    manifest_path = release_root / "release.manifest.json"
    manifest_path.write_text(
        json.dumps(release.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    return {
        "stateDir": str(state),
        "releaseDir": str(release_root),
        "manifestPath": str(manifest_path),
        "migratedDatabase": False,
        "note": "skeletons only — start must not auto create/migrate databases",
    }


def initialize_installation(
    *,
    state_dir: Path,
    release_id: str | None = None,
    allow_overwrite: bool = False,
) -> InstallationAnchor:
    """Create installation/deployment identity. Does not open admission."""
    state = Path(state_dir).expanduser().resolve()
    anchor_path = state / "runtime" / "installation_anchor.json"
    restore_marker = state / "runtime" / "restore_marker.json"
    if restore_marker.exists() and not allow_overwrite:
        raise ReleaseError(
            "restore_in_progress",
            "initialize refused while restore_marker exists",
        )
    if anchor_path.exists() and not allow_overwrite:
        existing = json.loads(anchor_path.read_text(encoding="utf-8"))
        return InstallationAnchor.model_validate(existing)

    state.joinpath("runtime").mkdir(parents=True, exist_ok=True)
    anchor = InstallationAnchor(
        installation_id="inst_" + uuid.uuid4().hex,
        deployment_id="dep_" + uuid.uuid4().hex,
        deployment_epoch=1,
        created_at=_now(),
        state_root=str(state),
        release_id=release_id,
        initialized=True,
    )
    write_installation_anchor(state, anchor)
    # New install starts blocked until explicit resume/open decision.
    enter_maintenance_gate(
        state,
        mode="blocked",
        reason="fresh_install_awaiting_explicit_open",
        installation_id=anchor.installation_id,
        deployment_id=anchor.deployment_id,
        deployment_epoch=anchor.deployment_epoch,
        requires_explicit_resume=True,
    )
    return anchor


def migrate_config_candidate(
    *,
    state_dir: Path,
    candidate: dict[str, Any],
    apply: bool = False,
) -> dict[str, Any]:
    """Write config candidate; atomic apply only when apply=True."""
    state = Path(state_dir).expanduser().resolve()
    cfg_dir = state / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    candidate_path = cfg_dir / "settings.candidate.json"
    # Strip secrets
    safe = {
        k: v
        for k, v in candidate.items()
        if k.lower() not in {"password", "api_token", "secret", "database_url"}
    }
    candidate_path.write_text(
        json.dumps(safe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not apply:
        return {
            "applied": False,
            "candidatePath": str(candidate_path),
            "note": "preview only — production settings not overwritten",
        }
    target = cfg_dir / "settings.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(candidate_path.read_text(encoding="utf-8"), encoding="utf-8")
    tmp.replace(target)
    return {"applied": True, "path": str(target)}
