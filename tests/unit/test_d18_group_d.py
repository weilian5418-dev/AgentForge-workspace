"""D18-15～17: references, pins, preview (no mark), safe GC dry_run."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agentforge.contracts.artifact_bus import GcRequest
from agentforge.contracts.lifecycle import StorageResourceRef
from agentforge.lifecycle.executor import mark_candidates, safe_gc
from agentforge.lifecycle.ownership import NEVER_AUTO_GC, classify_suspected_orphan
from agentforge.lifecycle.pins import create_backup_pin, pinned_hashes, reset_pins_for_tests
from agentforge.lifecycle.planner import approve_cleanup, preview_cleanup
from agentforge.lifecycle.references import (
    ReferenceProviderRegistry,
    build_default_reference_registry,
    expand_manifest_refs,
    validate_reference_coverage,
)
from agentforge.lifecycle.repository import reset_lifecycle_store_for_tests
from agentforge.queries.authorization import AuthenticatedPrincipal


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_pins_for_tests()
    reset_lifecycle_store_for_tests()
    yield
    reset_pins_for_tests()
    reset_lifecycle_store_for_tests()


def _principal(*scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:test",
        scopes=frozenset(scopes),
    )


def test_missing_provider_fail_closes_physical_sweep() -> None:
    registry = ReferenceProviderRegistry()
    registry.register("artifacts", lambda _s: [], required=True)
    # pins required in default but missing here
    registry.required_modules.add("pins")
    info = validate_reference_coverage(registry)
    assert info["coverage"] == "incomplete"
    assert info["physicalSweepAllowed"] is False


def test_default_registry_registers_required_modules() -> None:
    registry = build_default_reference_registry()
    info = validate_reference_coverage(registry)
    assert info["coverage"] == "complete"
    assert "artifacts" in info["registered"]
    assert "pins" in info["registered"]


def test_expand_manifest_refs_strict_schema_only() -> None:
    refs = expand_manifest_refs(
        {
            "contentHash": "a" * 64,
            "noise": "not-a-hash-even-if-long-" + ("b" * 40),
            "objects": [{"objectHash": "c" * 64}],
        }
    )
    assert "a" * 64 in refs
    assert "c" * 64 in refs
    assert len(refs) == 2


def test_preview_does_not_mutate_and_blocks_physical_when_incomplete() -> None:
    preview = preview_cleanup(
        None,
        _principal(),
        object_hashes=["d" * 64],
    )
    assert preview.dry_run is True
    assert preview.candidate_state_mutated is False
    assert preview.physical_delete_allowed is False
    assert preview.reference_coverage == "incomplete"
    assert any(
        i.decision in {"needs_review", "protected", "delete_candidate"} for i in preview.items
    )


def test_backup_pin_protects_hash() -> None:
    h = "e" * 64
    create_backup_pin(
        roots=[StorageResourceRef(resource_kind="object", object_hash=h)],  # type: ignore[arg-type]
        created_by="user:test",
    )
    assert h in pinned_hashes()
    preview = preview_cleanup(None, _principal(), object_hashes=[h])
    item = next(i for i in preview.items if i.object_hash == h)
    assert item.decision == "protected"
    assert "backup_pin" in item.reasons or "read_pin" in item.reasons


def test_stale_preview_hash_rejected() -> None:
    preview = preview_cleanup(None, _principal(), object_hashes=["f" * 64])
    with pytest.raises(Exception) as exc:
        approve_cleanup(
            preview,
            preview_hash="0" * 64,
            approve=True,
            allow_physical_delete=True,
            actor_ref="user:test",
        )
    assert getattr(exc.value, "code", "") == "stale_preview"


def test_mark_candidates_dry_run_writes_nothing() -> None:
    session = MagicMock()
    marked = mark_candidates(session, hashes=["a" * 64], dry_run=True)
    assert marked == ["a" * 64]
    session.get.assert_not_called()
    session.flush.assert_not_called()


def test_safe_gc_dry_run_does_not_set_gc_marked_at() -> None:
    obj = MagicMock()
    obj.content_hash = "1" * 64
    obj.gc_marked_at = None
    obj.gc_protect_until = None

    session = MagicMock()
    content_list = MagicMock()
    content_list.all.return_value = [obj]
    empty = MagicMock()
    empty.all.return_value = []
    # pinned_hashes(session) queries ResourcePinRow first; content objects second.
    session.scalars.side_effect = [empty, content_list]

    registry = ReferenceProviderRegistry()
    for name in ("artifacts", "delivery", "stages", "evidence", "pins"):
        registry.register(name, lambda _s: [], required=True)

    store = MagicMock()
    result = safe_gc(
        session,
        store,
        dry_run=True,
        physical_delete_allowed=False,
        registry=registry,
    )
    assert result["dry_run"] is True
    assert result["candidateStateMutated"] is False
    assert obj.gc_marked_at is None
    store.delete.assert_not_called()


def test_artifact_bus_gc_dry_run_preserves_unmarked(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentforge.artifacts.service import ArtifactService

    session = MagicMock()
    store = MagicMock()
    service = ArtifactService(session, store)
    captured: dict[str, object] = {}

    def _safe_gc(sess, stor, **kwargs):  # noqa: ANN001
        captured.update(kwargs)
        return {
            "marked": ["ab" * 32],
            "deleted": [],
            "skipped_protected": [],
            "failed": [],
            "dry_run": True,
            "candidateStateMutated": False,
        }

    import agentforge.lifecycle.executor as ex

    monkeypatch.setattr(ex, "safe_gc", _safe_gc)
    result = service.gc(GcRequest.model_validate({"dryRun": True, "graceSeconds": 60}))
    assert result.dry_run is True
    assert result.deleted == []
    assert captured.get("dry_run") is True


def test_user_repo_never_auto_gc() -> None:
    assert "user_repo" in NEVER_AUTO_GC
    orphan = classify_suspected_orphan(Path("D:/Users/someone/repo"), owned=[])
    assert orphan["status"] == "suspected_orphan"
