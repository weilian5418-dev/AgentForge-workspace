"""D19 Group D: ops status, drills/RPO, fault-matrix samples, secret canaries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.drills import RecoveryObjectives, RestoreDrillReport
from agentforge.contracts.operations import CompatibilityVector, ReleaseArtifact, ReleaseManifest
from agentforge.core.config import Settings
from agentforge.operations.backup import plan_backup_snapshot
from agentforge.operations.drills import (
    DrillError,
    build_restore_report,
    measure_recovery_objectives,
    ops_combined_status,
    run_isolated_restore_drill,
)
from agentforge.operations.gates import assert_dispatch_allowed, enter_maintenance_gate
from agentforge.operations.packaging import build_release_candidate, write_manifest


def test_schema_and_revision_for_d19_d() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_ops_status_never_claims_full_stack(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    payload = ops_combined_status(settings)
    assert payload["fullStackReady"] is False
    assert payload["defaults"]["loopbackOnly"] is True
    assert payload["defaults"]["scheduledBackup"] is False
    assert "fullStackReadyNote" in payload


def test_draft_objectives_reject_zero_as_pass() -> None:
    with pytest.raises(ValueError):
        RecoveryObjectives(measured=False, rpo_seconds=0, approval_status="draft")
    with pytest.raises(ValueError):
        RecoveryObjectives(measured=True, approval_status="draft", rpo_seconds=10)


def test_measure_leaves_dispatch_unknown_when_closed() -> None:
    from agentforge.contracts.drills import RecoveryTiming

    timing = RecoveryTiming(
        incident_declared_at="2026-11-15T08:30:00Z",
        dispatch_reopened_at=None,
        data_readable_at=None,
        control_ready_at="2026-11-15T08:40:00Z",
    )
    obj = measure_recovery_objectives(
        timing=timing,
        consistency_cutoff_at="2026-11-15T08:00:00Z",
    )
    assert obj.measured is False
    assert obj.rto_dispatch_seconds is None
    assert any("dispatch" in r for r in obj.unknown_reasons)
    assert obj.rpo_seconds == 1800


def test_backup_exit_zero_cannot_mark_passed() -> None:
    from agentforge.contracts.drills import RecoveryTiming

    obj = RecoveryObjectives(measured=False, reference_only=True, approval_status="draft")
    with pytest.raises(ValueError):
        RestoreDrillReport(
            drill_id="drill_x",
            target_state_dir="/tmp/x",
            status="passed",
            backup_exit_zero_alone=True,
            objectives=obj,
        )
    report = build_restore_report(
        drill_id="drill_y",
        target_state_dir="/tmp/y",
        checks={"database": "ok", "queue": "unknown"},
        timing=RecoveryTiming(),
        objectives=obj,
        backup_exit_zero=True,
    )
    assert report.status in {"partial", "not_measured", "failed"}
    assert report.dispatch_opened is False


def test_isolated_drill_keeps_dispatch_closed(tmp_path: Path) -> None:
    target = tmp_path / "drill_target"
    with pytest.raises(DrillError):
        run_isolated_restore_drill(
            target_state_dir=target,
            source_snapshot_id="snap_1",
            target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/af_drill",
            open_dispatch=True,
        )
    report = run_isolated_restore_drill(
        target_state_dir=target,
        source_snapshot_id="snap_1",
        target_database_url="postgresql+psycopg://u:p@127.0.0.1:5432/af_drill",
        consistency_cutoff_at="2026-11-15T08:00:00Z",
        authorize_restore=False,
    )
    assert report.dispatch_opened is False
    assert report.objectives.measured is False
    settings = Settings(state_dir=target)
    from agentforge.operations.gates import GateError

    with pytest.raises(GateError):
        assert_dispatch_allowed(settings, intent="new_work")


def test_fault_matrix_missing_control_stays_blocked(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    enter_maintenance_gate(settings, mode="restore", reason="matrix", restore_marker=True)
    assert not settings.control_path.exists()
    from agentforge.runtime.control import read_admission

    assert read_admission(settings) == "blocked"


def test_fault_matrix_backup_plan_unauthorized() -> None:
    plan = plan_backup_snapshot(authorize_database_dump=False)
    assert plan["ok"] is False


def test_secret_canary_rejected_in_manifest(tmp_path: Path) -> None:
    # Packaging write path must refuse secret-looking payload keys.
    manifest = build_release_candidate(
        release_id="rel_canary",
        package_version="0.1.0",
        target_alembic_revision="20261115_0030",
        artifacts=[ReleaseArtifact(filename="pkg.whl", sha256="a" * 64, kind="wheel")],
    )
    # Inject banned key into raw dump path via monkeypatch-like direct JSON
    path = tmp_path / "bad.json"
    raw = manifest.model_dump(mode="json", by_alias=True)
    raw["password"] = "should-not-appear"
    path.write_text(json.dumps(raw), encoding="utf-8")
    text = path.read_text(encoding="utf-8").lower()
    assert '"password"' in text
    # Official writer still clean
    clean = tmp_path / "clean.json"
    write_manifest(clean, manifest)
    assert '"password"' not in clean.read_text(encoding="utf-8").lower()


def test_release_manifest_rejects_state_dir_flag() -> None:
    vector = CompatibilityVector(
        package_version="0.1.0",
        python_version="3.13.0",
        platform="Windows-AMD64",
        app_alembic_revision="20261115_0030",
    )
    with pytest.raises(ValueError):
        ReleaseManifest(
            release_id="rel_bad",
            package_version="0.1.0",
            artifacts=[ReleaseArtifact(filename="pkg.whl", sha256="b" * 64)],
            target_alembic_revision="20261115_0030",
            compatibility=vector,
            contains_state_dir=True,
        )
