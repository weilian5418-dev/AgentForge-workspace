"""Install preflight for ordinary-user targets (D19-03)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from agentforge.contracts.operations import InstallPrepareResult, ReleaseManifest
from agentforge.operations.releases import ReleaseError, validate_release_manifest


def prepare_install(
    *,
    target_state_dir: str | Path,
    release: ReleaseManifest | dict[str, object] | None = None,
    allow_network: bool = False,
    install_system_service: bool = False,
    open_public_network: bool = False,
    modify_firewall: bool = False,
    take_over_database: bool = False,
) -> InstallPrepareResult:
    blockers: list[str] = []
    warnings: list[str] = []

    if install_system_service:
        blockers.append("install_system_service_not_authorized_in_default_path")
    if open_public_network:
        blockers.append("open_public_network_forbidden_without_explicit_ops_choice")
    if modify_firewall:
        blockers.append("firewall_change_forbidden")
    if take_over_database:
        blockers.append("refuse_to_take_over_external_database")
    if allow_network:
        warnings.append("network_allowed_but_no_implicit_product_download")

    target = Path(target_state_dir).expanduser()
    try:
        # Do not create yet — only diagnose
        parent = target if target.exists() else target.parent
        usage = shutil.disk_usage(parent if parent.exists() else Path.cwd())
        free = usage.free
    except OSError:
        free = None
        blockers.append("disk_unreadable")

    if free is not None and free < 200 * 1024 * 1024:
        blockers.append("disk_free_below_200MiB")

    py = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info[:2] != (3, 13):
        blockers.append(f"python_requires_3.13_got_{py}")

    if release is not None:
        try:
            validate_release_manifest(release)
        except (ReleaseError, ValueError) as exc:
            blockers.append(f"release_invalid:{exc}")

    # Existing restore/maintenance markers must not be overwritten by init later
    marker = target / "runtime" / "maintenance_gate.json"
    restore_marker = target / "runtime" / "restore_marker.json"
    if restore_marker.exists() or (
        marker.exists() and "restore" in marker.read_text(encoding="utf-8", errors="ignore")
    ):
        warnings.append("existing_restore_or_maintenance_marker — init must not overwrite")

    return InstallPrepareResult(
        ok=len(blockers) == 0,
        blockers=blockers,
        warnings=warnings,
        python_version=py,
        platform=sys.platform,
        target_state_dir=str(target),
        disk_free_bytes=free,
        note="preflight only — does not create venv, migrate DB, or start services",
    )
