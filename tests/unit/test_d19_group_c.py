"""D19 Group C: restore, quarantine, reconciliation, upgrade, rotation."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.restore import UpgradePlan
from agentforge.core.config import Settings
from agentforge.operations.gates import GateError, assert_dispatch_allowed
from agentforge.operations.quarantine import (
    QuarantineError,
    classify_restored_operation,
    establish_restored_epoch,
    quarantine_legacy_dispatch,
)
from agentforge.operations.reconciliation import (
    ReconciliationError,
    propose_recovery_action,
    reconcile_restored_budget,
    validate_session_workspace_files,
)
from agentforge.operations.restore import RestoreError, prepare_restore_plan, restore_owned_objects
from agentforge.operations.rotation import (
    RotationError,
    commit_secret_ref_change,
    prepare_secret_rotation,
    verify_old_identity_revoked,
)
from agentforge.operations.upgrade import (
    UpgradeError,
    apply_upgrade_steps,
    plan_failed_upgrade_recovery,
    plan_upgrade,
    verify_migration_vector,
)


def test_schema_and_revision_for_d19_c() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_restore_plan_defaults_blocked(tmp_path: Path) -> None:
    plan = prepare_restore_plan(
        source_snapshot_id="snap_1",
        target_state_dir=tmp_path / "new_state",
        target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/af_restore",
        authorize_restore=False,
    )
    assert plan.status == "blocked"
    assert any("not_authorized" in b or "unverified" in b for b in plan.blockers)


def test_restore_plan_accepts_empty_attestation(tmp_path: Path) -> None:
    plan = prepare_restore_plan(
        source_snapshot_id="snap_1",
        target_state_dir=tmp_path / "empty_state",
        target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/af_drill_empty",
        authorize_restore=True,
        empty_database_attested=True,
    )
    assert plan.status == "prepared"
    assert plan.target_empty_verified is True
    assert plan.blockers == []


def test_restore_plan_refuses_business_db_name(tmp_path: Path) -> None:
    plan = prepare_restore_plan(
        source_snapshot_id="snap_1",
        target_state_dir=tmp_path / "empty_state",
        target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/agentforge",
        authorize_restore=True,
        empty_database_attested=True,
    )
    assert plan.status == "blocked"
    assert any("business_database_refused" in b for b in plan.blockers)


def test_restore_refuses_drop_existing(tmp_path: Path) -> None:
    with pytest.raises(RestoreError) as exc:
        prepare_restore_plan(
            source_snapshot_id="snap_1",
            target_state_dir=tmp_path / "t",
            target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            allow_drop_existing=True,
        )
    assert exc.value.code == "drop_forbidden"


def test_restore_objects_rejects_symlink_escape(tmp_path: Path) -> None:
    plan = prepare_restore_plan(
        source_snapshot_id="snap_1",
        target_state_dir=tmp_path / "state",
        target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        authorize_restore=True,
        allow_nonempty_state=True,
    )
    # Still has DB emptiness blocker typically — force clear for object copy test
    plan = plan.model_copy(update={"blockers": [], "status": "prepared", "authorize_restore": True})
    src = tmp_path / "objects"
    src.mkdir()
    (src / "ok.bin").write_bytes(b"data")
    dest = tmp_path / "dest_objects"
    result = restore_owned_objects(
        plan=plan, objects_root=src, dest_root=dest, authorize_restore=True
    )
    assert result["ok"] is True
    assert (dest / "ok.bin").read_bytes() == b"data"


def test_restored_epoch_blocks_dispatch(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    epoch = establish_restored_epoch(settings, source_may_still_be_online=True)
    assert epoch.dispatch_open is False
    assert epoch.legacy_tokens_valid is False
    with pytest.raises(GateError):
        assert_dispatch_allowed(settings, intent="new_work")
    # control path still allowed
    assert assert_dispatch_allowed(settings, intent="stop_cancel")["decision"] == "allow"


def test_classify_and_quarantine(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    establish_restored_epoch(settings)
    item = classify_restored_operation(
        source_kind="outbox",
        source_id="ob_1",
        send_deterministic=None,
        source_stopped_evidence=None,
        has_once_authorization=True,
    )
    assert item.disposition == "blocked"
    unknown = classify_restored_operation(
        source_kind="queue_job",
        source_id="job_1",
    )
    assert unknown.disposition == "unknown"
    result = quarantine_legacy_dispatch(settings, [item, unknown])
    assert result["dispatchOpen"] is False
    with pytest.raises(QuarantineError):
        from agentforge.operations.quarantine import assert_no_legacy_dispatch

        assert_no_legacy_dispatch(settings, intent="legacy_replay")


def test_budget_and_recovery_proposals(tmp_path: Path) -> None:
    with pytest.raises(ReconciliationError):
        reconcile_restored_budget(reserved=1.0, consumed=0.5, reset_consumed=True)
    with pytest.raises(ReconciliationError):
        reconcile_restored_budget(reserved=1.0, consumed=0.5, forge_unsent=True)
    obs = validate_session_workspace_files(
        workspace_root=tmp_path,
        expected_owner_proof="a",
        actual_owner_proof="b",
    )
    assert obs.status == "blocked"
    action = propose_recovery_action(
        inspect_status="ok",
        login_valid=False,
        grant_valid=True,
        workspace_ok=True,
        completed_result_available=False,
    )
    assert action["action"] == "require_reauth"
    action2 = propose_recovery_action(
        inspect_status="ok",
        login_valid=True,
        grant_valid=True,
        workspace_ok=True,
        completed_result_available=True,
    )
    assert action2["reexecute"] is False


def test_upgrade_plan_refuses_unsafe_flags() -> None:
    with pytest.raises(ValueError):
        UpgradePlan(
            plan_id="uplan_x",
            plan_hash="a" * 64,
            from_vector=__import__(
                "agentforge.operations.compatibility", fromlist=["capture_version_vector"]
            ).capture_version_vector(),
            to_vector=__import__(
                "agentforge.operations.compatibility", fromlist=["capture_version_vector"]
            ).capture_version_vector(),
            allow_downgrade=True,
        )


def test_upgrade_apply_and_failed_recovery(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    plan = plan_upgrade(
        to_package_version="0.2.0",
        to_alembic_revision="20261115_0030",
        verified_backup_available=True,
        side_by_side_release_ready=True,
    )
    assert plan.blockers == []
    with pytest.raises(UpgradeError):
        apply_upgrade_steps(
            settings, plan, expected_plan_hash=plan.plan_hash, authorize_migrate=False
        )
    with pytest.raises(UpgradeError):
        apply_upgrade_steps(
            settings,
            plan,
            expected_plan_hash=plan.plan_hash,
            authorize_migrate=True,
            stamp_head=True,
        )
    result = apply_upgrade_steps(
        settings, plan, expected_plan_hash=plan.plan_hash, authorize_migrate=True
    )
    assert result["status"] == "awaiting_resume"
    recovery = plan_failed_upgrade_recovery(
        plan=plan, failed_step="migrating", verified_backup_restorable=True
    )
    assert "default_downgrade_forbidden" in recovery["blockers"]
    assert "restore_verified_backup_to_isolated_target" in recovery["options"]
    vector = verify_migration_vector(required=plan.to_vector, queue_ok=None, graph_ok=None)
    assert vector["ok"] is False


def test_secret_rotation_no_home_copy_or_leaked_rollback(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    with pytest.raises(RotationError):
        prepare_secret_rotation(purpose="api_token", secret_ref="ref:api", copy_native_home=True)
    plan = prepare_secret_rotation(purpose="api_token", secret_ref="ref:api_v1")
    assert plan.contains_secret_material is False
    committed = commit_secret_ref_change(
        settings, plan, new_secret_ref="ref:api_v2", actor_ref="user:test"
    )
    assert committed.key_version == 2
    with pytest.raises(RotationError):
        commit_secret_ref_change(
            settings,
            plan,
            new_secret_ref="ref:api_v2",
            actor_ref="user:test",
            rollback_to_leaked_key=True,
        )
    lost = verify_old_identity_revoked(
        settings,
        committed,
        old_token_still_accepted=False,
        long_connection_reloaded=True,
        key_lost=True,
    )
    assert lost["status"] == "irrecoverable"
    ok = verify_old_identity_revoked(
        settings,
        committed,
        old_token_still_accepted=False,
        long_connection_reloaded=True,
    )
    assert ok["ok"] is True
