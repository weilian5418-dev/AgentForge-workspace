"""A05: formal context.pack_build / summary_build worker paths."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.retrieval import ReadScopeSpec
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.worker import process_retrieval_intent


def _sha(n: int) -> str:
    return f"{n:064x}"


def test_pack_build_intent_incomplete_stays_honest() -> None:
    status = process_retrieval_intent(
        object(),
        SimpleNamespace(state_dir=Path(".")),
        intent_type="context.pack_build",
        payload={},
    )
    assert status == "unsupported_missing_operation"


def test_pack_build_worker_with_candidates(tmp_path: Path) -> None:
    store_root = tmp_path / "state"
    settings = SimpleNamespace(state_dir=store_root)
    builder = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    recipient = resolve_actor(
        actor_kind="agent",
        principal_id="agt_1",
        project_id="prj_1",
        instance_id="ain_1",
        attempt_id="att_1",
        run_id="run_1",
    )
    scope = resolve_effective_read_scope(
        actor=builder,
        work_package_scopes=[ReadScopeSpec(kind="directory", path="src")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    recipient_scope = resolve_effective_read_scope(
        actor=recipient,
        work_package_scopes=[ReadScopeSpec(kind="directory", path="src")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    added: list[object] = []

    class _Session:
        def get(self, _model: object, _key: str) -> None:
            return None

        def add(self, obj: object) -> None:
            added.append(obj)

    class _Uow:
        def __init__(self) -> None:
            self.session = _Session()

        def __enter__(self) -> _Uow:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    payload = {
        "runId": "run_1",
        "objective": "handoff",
        "maxPackBytes": 8192,
        "builderScope": scope.model_dump(mode="json", by_alias=True),
        "recipient": recipient.model_dump(mode="json", by_alias=True),
        "recipientScope": recipient_scope.model_dump(mode="json", by_alias=True),
        "candidates": [
            {
                "sliceRef": "slc_pack_1",
                "contentHash": _sha(1),
                "relativePath": "src/a.py",
                "text": "def alpha():\n    return 1\n",
                "reason": "issued_slice",
                "priority": "normal",
                "sourceSnapshotId": "rss_1",
            }
        ],
    }
    with patch(
        "agentforge.retrieval.worker.unit_of_work_connection",
        return_value=_Uow(),
    ):
        status = process_retrieval_intent(
            object(),
            settings,
            intent_type="context.pack_build",
            payload=payload,
        )
    assert status.startswith("ready:pck_")
    assert any(getattr(obj, "pack_hash", None) for obj in added)


def test_summary_build_from_pack_manifest(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from agentforge.retrieval.slice_store import persist_pack_manifest
    from agentforge.storage.models import ContextPackRow

    store_root = tmp_path / "state"
    store = ArtifactStore(store_root / "artifact_store")
    settings = SimpleNamespace(state_dir=store_root)
    manifest_ref = persist_pack_manifest(
        store,
        {
            "packId": "pck_sum_1",
            "packHash": _sha(9),
            "runId": "run_1",
            "members": [
                {
                    "sliceRef": "slc_1",
                    "contentHash": _sha(2),
                    "textHash": _sha(3),
                    "reason": "impl",
                    "bytes": 20,
                    "text": "alpha returns sum of inputs",
                }
            ],
            "missingReads": [],
        },
    )
    pack_row = ContextPackRow(
        id="pck_sum_1",
        project_id="prj_1",
        run_id="run_1",
        recipient_kind="user",
        recipient_principal_id="usr_1",
        recipient_instance_id=None,
        recipient_attempt_id=None,
        recipient_session_id=None,
        recipient_assignment_version=None,
        recipient_execution_generation=None,
        recipient_grant_version=None,
        source_versions_hash=_sha(4),
        policy_hash=_sha(5),
        pack_hash=_sha(9),
        manifest_object_ref=manifest_ref,
        status="ready",
        created_at=datetime.now(UTC),
        expires_at=None,
    )
    added: list[object] = []

    class _Session:
        def get(self, model: object, key: str) -> object | None:
            if key == "pck_sum_1":
                return pack_row
            return None

        def add(self, obj: object) -> None:
            added.append(obj)

    class _Uow:
        def __init__(self) -> None:
            self.session = _Session()

        def __enter__(self) -> _Uow:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    with patch(
        "agentforge.retrieval.worker.unit_of_work_connection",
        return_value=_Uow(),
    ):
        status = process_retrieval_intent(
            object(),
            settings,
            intent_type="context.summary_build",
            payload={"packId": "pck_sum_1"},
        )
    assert status.startswith("ready:sum_")
    assert any(getattr(obj, "pack_id", None) == "pck_sum_1" for obj in added)
