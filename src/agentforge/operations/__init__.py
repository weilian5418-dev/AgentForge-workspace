"""Install, upgrade, backup/restore operations (D19)."""

from agentforge.operations.backup import plan_backup_snapshot, run_consistent_pg_dump
from agentforge.operations.backup_policy import plan_backup_policy, preview_backup_retention
from agentforge.operations.compatibility import (
    capture_version_vector,
    evaluate_compatibility,
)
from agentforge.operations.drills import ops_combined_status, run_isolated_restore_drill
from agentforge.operations.gates import (
    assert_dispatch_allowed,
    enter_maintenance_gate,
    load_installation_anchor,
    resume_after_verified_maintenance,
)
from agentforge.operations.locks import acquire_maintenance_lock
from agentforge.operations.quarantine import establish_restored_epoch
from agentforge.operations.releases import validate_release_manifest
from agentforge.operations.restore import prepare_restore_plan
from agentforge.operations.rotation import prepare_secret_rotation
from agentforge.operations.snapshots import freeze_backup_inventory
from agentforge.operations.upgrade import plan_upgrade

__all__ = [
    "acquire_maintenance_lock",
    "assert_dispatch_allowed",
    "capture_version_vector",
    "enter_maintenance_gate",
    "establish_restored_epoch",
    "evaluate_compatibility",
    "freeze_backup_inventory",
    "load_installation_anchor",
    "ops_combined_status",
    "plan_backup_policy",
    "plan_backup_snapshot",
    "plan_upgrade",
    "prepare_restore_plan",
    "prepare_secret_rotation",
    "preview_backup_retention",
    "resume_after_verified_maintenance",
    "run_consistent_pg_dump",
    "run_isolated_restore_drill",
    "validate_release_manifest",
]
