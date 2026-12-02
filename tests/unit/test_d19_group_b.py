"""D19 Group B: durable pins, inventory, dump auth, encryption, retention."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agentforge.contracts.backup import BackupSnapshotView
from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.lifecycle import StorageResourceRef
from agentforge.core.config import Settings
from agentforge.lifecycle.pins import (
    PinError,
    create_backup_pin,
    create_backup_pin_transactional,
    pinned_hashes,
    release_pin,
    release_verified_pin,
    renew_backup_hold,
    reset_pins_for_tests,
)
from agentforge.lifecycle.planner import preview_cleanup
from agentforge.operations.backup import BackupError, plan_backup_snapshot, run_consistent_pg_dump
from agentforge.operations.backup_policy import (
    BackupPolicyError,
    plan_backup_policy,
    preview_backup_retention,
    schedule_authorized_backup,
    verify_backup_snapshot,
)
from agentforge.operations.encryption import EncryptionError, encrypt_backup_stream
from agentforge.operations.manifest import (
    ManifestError,
    verify_ciphertext_manifest,
    write_inventory_manifest,
)
from agentforge.operations.snapshots import freeze_backup_inventory, inventory_blocks_verified
from agentforge.operations.storage_backends import select_storage_backend, store_file
from agentforge.operations.trust import (
    TrustError,
    authenticate_backup_source,
    commit_verified_snapshot,
)
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import ResourcePinRow


@pytest.fixture(autouse=True)
def _reset_pins() -> None:
    reset_pins_for_tests()
    yield
    reset_pins_for_tests()


def test_schema_and_revision_for_d19_b() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_memory_pin_still_protects_preview() -> None:
    h = "e" * 64
    create_backup_pin(
        roots=[StorageResourceRef(resource_kind="object", object_hash=h)],  # type: ignore[arg-type]
        created_by="user:test",
    )
    assert h in pinned_hashes()
    principal = AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:test",
        scopes=frozenset(),
    )
    preview = preview_cleanup(None, principal, object_hashes=[h])
    item = next(i for i in preview.items if i.object_hash == h)
    assert item.decision == "protected"


def test_transactional_pin_uses_session() -> None:
    session = MagicMock()
    session.add = MagicMock()
    session.flush = MagicMock()
    h = "a" * 64
    view = create_backup_pin_transactional(
        session,
        roots=[StorageResourceRef(resource_kind="object", object_hash=h)],  # type: ignore[arg-type]
        created_by="user:test",
        kind="backup",
    )
    assert view.pin_id.startswith("pin_")
    session.add.assert_called_once()
    row = session.add.call_args[0][0]
    assert isinstance(row, ResourcePinRow)
    assert row.pin_kind == "backup"


def test_backup_hold_not_released_without_verified() -> None:
    session = MagicMock()
    row = ResourcePinRow(
        id="pin_hold1",
        pin_kind="hold",
        pin_version=1,
        roots_json=[{"resourceKind": "object", "objectHash": "b" * 64}],
        expires_at=datetime.now(UTC) - timedelta(hours=1),
        created_by="user:test",
    )
    session.get.return_value = row
    with pytest.raises(PinError) as exc:
        release_verified_pin(session, "pin_hold1", actor_ref="user:test", verified=False)
    assert exc.value.code == "not_verified"
    with pytest.raises(PinError):
        release_pin("pin_hold1", actor_ref="user:test", session=session)


def test_renew_backup_hold_bumps_version() -> None:
    session = MagicMock()
    row = ResourcePinRow(
        id="pin_b1",
        pin_kind="backup",
        pin_version=1,
        roots_json=[{"resourceKind": "object", "objectHash": "c" * 64}],
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        created_by="user:test",
    )
    session.get.return_value = row
    view = renew_backup_hold(session, "pin_b1", actor_ref="user:test", extend_seconds=60)
    assert view.pin_version == 2
    session.flush.assert_called()


def test_freeze_inventory_incomplete_without_providers() -> None:
    from agentforge.lifecycle.references import ReferenceProviderRegistry

    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    registry = ReferenceProviderRegistry()
    registry.required_modules.add("artifacts")
    inv = freeze_backup_inventory(session, registry=registry)
    assert inv.reference_coverage == "incomplete"
    assert inventory_blocks_verified(inv) is True


def test_dump_requires_authorization(tmp_path: Path) -> None:
    with pytest.raises(BackupError) as exc:
        run_consistent_pg_dump(
            database_url="postgresql+psycopg://u:p@127.0.0.1/db",
            output_path=tmp_path / "x.dump",
            authorize_database_dump=False,
        )
    assert exc.value.code == "not_authorized"
    plan = plan_backup_snapshot(authorize_database_dump=False)
    assert plan["ok"] is False


def test_encrypt_refuses_plaintext_and_missing_key(tmp_path: Path) -> None:
    src = tmp_path / "plain.bin"
    src.write_bytes(b"hello-backup-bytes")
    with pytest.raises(EncryptionError):
        encrypt_backup_stream(
            source_path=src,
            dest_path=tmp_path / "out.bin",
            key_ref="k1",
            allow_plaintext_fallback=True,
        )
    with pytest.raises(EncryptionError):
        encrypt_backup_stream(
            source_path=src,
            dest_path=tmp_path / "out.bin",
            key_ref="missing-key",
        )


def test_encrypt_roundtrip_with_env_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTFORGE_BACKUP_KEY_TESTKEY", "unit-test-backup-key-material")
    src = tmp_path / "plain.bin"
    src.write_bytes(b"hello-backup-bytes-1234567890")
    dest = tmp_path / "cipher.bin"
    result = encrypt_backup_stream(
        source_path=src,
        dest_path=dest,
        key_ref="testkey",
        backend="local_directory",
    )
    assert result["ok"] is True
    assert dest.is_file()
    assert dest.read_bytes()[:4] == b"AFB1"
    assert result["plaintextFallback"] is False


def test_trust_rejects_bad_signature_and_partial_latest() -> None:
    auth = authenticate_backup_source(
        manifest_hash="a" * 64,
        signature="deadbeef",
        trust_root_ref="root1",
    )
    assert auth["ok"] is False
    with pytest.raises(TrustError):
        commit_verified_snapshot(
            snapshot_dir=Path("."),
            snapshot_id="snap_1",
            manifest_hash="a" * 64,
            partial=True,
        )


def test_storage_backend_local(tmp_path: Path) -> None:
    backend = select_storage_backend("local_directory", root=tmp_path / "store")
    assert backend["usable"] is True
    src = tmp_path / "f.bin"
    src.write_bytes(b"data")
    dest = store_file(backend=backend, source=src, relative_name="a/f.bin")
    assert dest.is_file()


def test_retention_protects_sole_verified_and_parent() -> None:
    policy = plan_backup_policy(retain_verified_days=1, retain_minimum_verified=1)
    policy = policy.model_copy(update={"last_verified_snapshot_id": "snap_old"})
    old = BackupSnapshotView(
        snapshot_id="snap_old",  # type: ignore[arg-type]
        status="verified",
        cutoff_at=(datetime.now(UTC) - timedelta(days=30)).isoformat().replace("+00:00", "Z"),
        ciphertext_manifest_hash="d" * 64,  # type: ignore[arg-type]
        verified=True,
        partial=False,
    )
    child = BackupSnapshotView(
        snapshot_id="snap_child",  # type: ignore[arg-type]
        status="verified",
        cutoff_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        ciphertext_manifest_hash="e" * 64,  # type: ignore[arg-type]
        parent_snapshot_id="snap_old",  # type: ignore[arg-type]
        verified=True,
        partial=False,
    )
    preview = preview_backup_retention(policy, [old, child])
    by_id = {i.snapshot_id: i for i in preview.items}
    assert by_id["snap_old"].action in {"keep", "blocked"}
    assert preview.physical_delete_allowed is False
    assert "incremental_parent" in by_id["snap_old"].reasons or by_id["snap_old"].action == "keep"


def test_schedule_requires_explicit_auth() -> None:
    policy = plan_backup_policy()
    with pytest.raises(BackupPolicyError):
        schedule_authorized_backup(policy, authorize_schedule=False, enable_cron=True)
    enabled = schedule_authorized_backup(policy, authorize_schedule=True, enable_cron=True)
    assert enabled.schedule_authorized is True


def test_partial_snapshot_cannot_verify_as_good() -> None:
    with pytest.raises(ValueError):
        BackupSnapshotView(
            snapshot_id="snap_p",  # type: ignore[arg-type]
            status="verified",
            verified=True,
            partial=True,
        )
    snap = BackupSnapshotView(
        snapshot_id="snap_p2",  # type: ignore[arg-type]
        status="partial",
        verified=False,
        partial=True,
    )
    assert verify_backup_snapshot(snap)["ok"] is False


def test_inventory_manifest_write(tmp_path: Path) -> None:
    from agentforge.lifecycle.references import ReferenceProviderRegistry

    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    registry = ReferenceProviderRegistry()
    registry.register("artifacts", lambda _s: [], required=True)
    inv = freeze_backup_inventory(session, registry=registry)
    path = tmp_path / "inv.json"
    digest = write_inventory_manifest(path, inv)
    assert len(digest) == 64
    assert path.is_file()
    with pytest.raises(ManifestError):
        verify_ciphertext_manifest(manifest_path=path, expected_hash="0" * 64)
