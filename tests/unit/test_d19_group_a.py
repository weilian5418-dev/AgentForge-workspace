"""D19 Group A: release, install, gate, supervisor, drain, locks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.operations import (
    CompatibilityVector,
    ReleaseArtifact,
    ReleaseManifest,
)
from agentforge.core.config import Settings
from agentforge.operations.compatibility import (
    capture_version_vector,
    evaluate_compatibility,
)
from agentforge.operations.gates import (
    GateError,
    assert_dispatch_allowed,
    enter_maintenance_gate,
)
from agentforge.operations.install import initialize_installation
from agentforge.operations.locks import MaintenanceLockError, acquire_maintenance_lock
from agentforge.operations.packaging import build_release_candidate
from agentforge.operations.preflight import prepare_install
from agentforge.operations.releases import ReleaseError, validate_release_manifest
from agentforge.runtime.control import read_admission, write_admission
from agentforge.runtime.drain_providers import DRAIN_PROVIDERS, collect_full_drain_report
from agentforge.runtime.ownership import classify_component
from agentforge.runtime.supervisor import SupervisorError, stop_owned_component


def test_schema_and_revision_for_d19() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def _sha(n: int = 64) -> str:
    return "a" * n


def test_release_manifest_rejects_secrets_and_state() -> None:
    vector = CompatibilityVector(
        package_version="0.1.0",
        python_version="3.13.0",
        platform="Windows-AMD64",
        app_alembic_revision="20261115_0030",
    )
    with pytest.raises(ValueError):
        ReleaseManifest(
            release_id="rel_1",
            package_version="0.1.0",
            artifacts=[
                ReleaseArtifact(filename="pkg.whl", sha256=_sha(), kind="wheel"),
            ],
            target_alembic_revision="20261115_0030",
            compatibility=vector,
            contains_secrets=True,
        )


def test_validate_release_rejects_forbidden_artifact_name() -> None:
    vector = CompatibilityVector(
        package_version="0.1.0",
        python_version="3.13.0",
        platform="Windows-AMD64",
        app_alembic_revision="20261115_0030",
    )
    manifest = ReleaseManifest(
        release_id="rel_1",
        package_version="0.1.0",
        artifacts=[
            ReleaseArtifact(filename=".env.backup", sha256=_sha(), kind="manifest"),
        ],
        target_alembic_revision="20261115_0030",
        compatibility=vector,
    )
    with pytest.raises(ReleaseError):
        validate_release_manifest(manifest)


def test_compatibility_unknown_when_queue_unmeasured() -> None:
    required = CompatibilityVector(
        package_version="0.1.0",
        python_version="3.13.0",
        platform="Windows-AMD64",
        app_alembic_revision="20261115_0030",
        queue_schema_version="q1",
    )
    actual = capture_version_vector(package_version="0.1.0")
    actual = actual.model_copy(
        update={"app_alembic_revision": "20261115_0030", "queue_schema_version": None}
    )
    report = evaluate_compatibility(required=required, actual=actual)
    assert report.decision in {"unknown", "compatible", "blocked"}
    assert report.installed_equals_usable is False
    if required.queue_schema_version and actual.queue_schema_version is None:
        assert report.decision == "unknown"


def test_build_release_candidate_roundtrip(tmp_path: Path) -> None:
    manifest = build_release_candidate(
        release_id="rel_test",
        package_version="0.1.0",
        target_alembic_revision="20261115_0030",
        artifacts=[
            ReleaseArtifact(filename="agentforge.whl", sha256=_sha(), kind="wheel"),
        ],
    )
    assert manifest.contains_secrets is False
    out = tmp_path / "release.manifest.json"
    from agentforge.operations.packaging import write_manifest

    write_manifest(out, manifest)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert "password" not in json.dumps(loaded).lower()


def test_prepare_install_blocks_system_service(tmp_path: Path) -> None:
    result = prepare_install(
        target_state_dir=tmp_path / "state",
        install_system_service=True,
    )
    assert result.ok is False
    assert any("system_service" in b for b in result.blockers)


def test_initialize_starts_blocked(tmp_path: Path) -> None:
    from agentforge.operations.gates import (
        effective_gate_mode,
        load_maintenance_gate,
        start_may_open_admission,
    )

    state = tmp_path / "state"
    anchor = initialize_installation(state_dir=state)
    gate = load_maintenance_gate(state)
    assert gate is not None
    assert gate.mode == "blocked"
    assert gate.requires_explicit_resume is True
    settings = Settings(state_dir=state)
    may, reason = start_may_open_admission(settings)
    assert may is False
    assert "resume" in reason or "gate" in reason
    assert effective_gate_mode(settings) == "blocked"
    assert anchor.initialized is True


def test_missing_control_file_not_open_under_restore(tmp_path: Path) -> None:
    state = tmp_path / "state"
    settings = Settings(state_dir=state)
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    enter_maintenance_gate(
        settings,
        mode="restore",
        reason="test_restore",
        restore_marker=True,
    )
    # No control file written — historically defaulted to open
    assert not settings.control_path.exists()
    assert read_admission(settings) == "blocked"
    with pytest.raises(GateError):
        assert_dispatch_allowed(settings, intent="new_work")
    # stop/cancel still allowed
    allowed = assert_dispatch_allowed(settings, intent="stop_cancel")
    assert allowed["decision"] == "allow"


def test_resume_requires_explicit_flags(tmp_path: Path) -> None:
    from agentforge.operations.gates import resume_after_verified_maintenance

    state = tmp_path / "state"
    initialize_installation(state_dir=state)
    settings = Settings(state_dir=state)
    # clear restore marker path if any
    marker = settings.runtime_dir / "restore_marker.json"
    marker.unlink(missing_ok=True)
    with pytest.raises(GateError):
        resume_after_verified_maintenance(settings, actor_ref="tester")
    gate = resume_after_verified_maintenance(
        settings, actor_ref="tester", acknowledge_risks=True, verified=True
    )
    assert gate.mode == "open"
    write_admission(settings, "open")
    assert_dispatch_allowed(settings, intent="new_work")


def test_supervisor_refuses_external_stop() -> None:
    assert classify_component("postgres") == "external"
    with pytest.raises(SupervisorError) as exc:
        stop_owned_component("postgres")
    assert exc.value.code == "refuse_stop_external"


def test_maintenance_file_lock(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path / "state")
    # Empty string disables PG advisory lock even if .env has DATABASE_URL.
    lock = acquire_maintenance_lock(settings, installation_id="inst_test", database_url="")
    assert lock.lock_id.startswith("mlock_")
    with pytest.raises(MaintenanceLockError):
        acquire_maintenance_lock(settings, installation_id="inst_test", database_url="")
    lock.release()
    lock2 = acquire_maintenance_lock(settings, installation_id="inst_test", database_url="")
    lock2.release()


def test_drain_providers_registered() -> None:
    assert "collaboration" in DRAIN_PROVIDERS
    assert "runner" in DRAIN_PROVIDERS
    assert "backup" in DRAIN_PROVIDERS


def test_full_drain_unknown_without_db() -> None:
    # Providers that touch session will yield unknown/error — never verified_empty alone
    # when stubs report unknown.
    class Sess:
        def scalars(self, *_a, **_k):
            return iter(())

        def connection(self):
            class C:
                def execute(self, *_a, **_k):
                    class R:
                        def scalar(self):
                            return None

                    return R()

            return C()

    report = collect_full_drain_report(Sess())  # type: ignore[arg-type]
    assert report["drainComplete"] is False
    assert report["verification"] in {"unknown", "pending"}
