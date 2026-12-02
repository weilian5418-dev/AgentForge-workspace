"""Regression for rereview R03/R04/R06/R08."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.retrieval import ReadScopeSpec, SliceRange
from agentforge.document_artifacts.pptx_generation import SlideDeckSpec, generate_pptx
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.contexts import PackCandidate, build_context_pack
from agentforge.retrieval.indexer import build_staging_from_descriptor
from agentforge.retrieval.repository import RetrievalRepositoryError, claim_operation
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.slice_store import clear_memory, load_from_store
from agentforge.retrieval.slices import (
    SliceDescriptor,
    clear_slice_store,
    issue_slice_ref,
    resolve_slice_ref,
)
from agentforge.retrieval.sources import FixedSourceDescriptor, SourceFileEntry
from agentforge.retrieval.transfers import TransferError, resolve_pack_for_delivery
from agentforge.retrieval.worker import process_retrieval_intent


def _sha(data: bytes | int = 0) -> str:
    if isinstance(data, int):
        return f"{data:064x}"
    return hashlib.sha256(data).hexdigest()


def test_slice_ref_survives_memory_clear_via_store(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "store")
    desc = SliceDescriptor(
        schema_version="1",
        source_snapshot_id="rss_1",
        source_binding_hash=_sha(1),
        file_id="file_a",
        relative_path="a.py",
        content_hash=_sha(b"x"),
        range=SliceRange(unit="byte", start=0, end=1),
        extractor_version="extract-utf8-v1",
    )
    ref = issue_slice_ref(desc, store=store)
    from agentforge.retrieval.slices import SliceError

    clear_slice_store()
    clear_memory()
    with pytest.raises(SliceError) as missing:
        resolve_slice_ref(ref)
    assert missing.value.code == "slice_ref_unknown"
    restored = resolve_slice_ref(ref, store=store)
    assert restored.content_hash == desc.content_hash
    assert load_from_store(store, ref) is not None


def test_pack_persist_and_recover_members(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "store")
    text = "evidence line for pack recovery"
    content_hash = store.put_bytes(text.encode("utf-8"))
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    desc = SliceDescriptor(
        schema_version="1",
        source_snapshot_id="rss_1",
        source_binding_hash=scope.scope_hash,
        file_id="file_a",
        relative_path="a.py",
        content_hash=content_hash,
        range=SliceRange(unit="byte", start=0, end=len(text.encode())),
        extractor_version="extract-utf8-v1",
    )
    ref = issue_slice_ref(desc, store=store)

    class _Session:
        def __init__(self) -> None:
            self.rows: list[object] = []

        def add(self, row: object) -> None:
            self.rows.append(row)

        def get(self, model: object, key: str) -> object | None:
            for row in self.rows:
                if getattr(row, "id", None) == key:
                    return row
            return None

    session = _Session()
    result = build_context_pack(
        builder_scope=scope,
        recipient=actor,
        recipient_scope=scope,
        run_id="run_1",
        candidates=[
            PackCandidate(
                slice_ref=ref,
                content_hash=content_hash,
                relative_path="a.py",
                text=text,
                reason="evidence",
                priority="mandatory",
                source_snapshot_id="rss_1",
            )
        ],
        session=session,
        store=store,
    )
    assert result.pack is not None
    assert len(result.pack.members) == 1
    pack_row = next(r for r in session.rows if getattr(r, "id", "").startswith("pck_"))
    assert pack_row.manifest_object_ref
    assert pack_row.manifest_object_ref and store.has(pack_row.manifest_object_ref)

    recovered = resolve_pack_for_delivery(
        session, pack_id=result.pack.pack_id, current_actor=actor, store=store
    )
    assert len(recovered.members) == 1
    assert recovered.members[0].slice_ref == ref
    assert recovered.pack_hash == result.pack.pack_hash

    with pytest.raises(TransferError) as exc:
        resolve_pack_for_delivery(
            session, pack_id=result.pack.pack_id, current_actor=actor, store=None
        )
    assert exc.value.code == "store_required"


def test_pptx_indexed_not_binary_nul(tmp_path: Path) -> None:
    data, _meta = generate_pptx(
        SlideDeckSpec.model_validate(
            {"title": "T", "slides": [{"title": "S1", "bullets": ["a"], "notes": "n"}]}
        )
    )
    content_hash = hashlib.sha256(data).hexdigest()
    store = SimpleNamespace(
        get_bytes=lambda h: data if h == content_hash else (_ for _ in ()).throw(KeyError(h))
    )
    descriptor = FixedSourceDescriptor(
        source_kind="candidate",
        project_id="prj_1",
        source_ref="cand_1",
        binding_hash=_sha(1),
        manifest_hash=_sha(2),
        files=(
            SourceFileEntry(
                file_id="file_pptx",
                relative_path="deck.pptx",
                content_hash=content_hash,
                size=len(data),
                media_type=(
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                ),
            ),
        ),
    )
    _staging, manifest = build_staging_from_descriptor(
        operation_id="rop_pptx",
        source_id="rss_1",
        descriptor=descriptor,
        store=store,
        staging_root=tmp_path,
        claim_token="claim_pptx",
    )
    assert manifest.indexed == 1
    assert manifest.excluded == 0
    assert not any(f.exclusion_reason == "binary_nul" for f in manifest.files)


def test_claim_cas_second_worker_rejected() -> None:
    class _Result:
        def __init__(self, n: int) -> None:
            self.rowcount = n

    class _Session:
        def __init__(self) -> None:
            self.op = SimpleNamespace(
                id="rop_1",
                status="accepted",
                claim_token=None,
                dispatch_started_at=None,
                updated_at=None,
            )
            self._updates = 0

        def execute(self, _stmt: object) -> _Result:
            self._updates += 1
            if self._updates == 1:
                self.op.status = "dispatching"
                self.op.claim_token = "claim_a"
                self.op.dispatch_started_at = datetime.now(UTC)
                return _Result(1)
            return _Result(0)

        def get(self, _model: object, _key: str) -> object:
            return self.op

    session = _Session()
    first = claim_operation(session, operation_id="rop_1", claim_token="claim_a")
    assert first.claim_token == "claim_a"
    with pytest.raises(RetrievalRepositoryError) as exc:
        claim_operation(session, operation_id="rop_1", claim_token="claim_b")
    assert exc.value.code == "claim_held"


def test_pack_worker_intent_not_silent_accept() -> None:
    class _Session:
        def get(self, _model: object, _key: str) -> None:
            return None

    class _Uow:
        def __enter__(self) -> SimpleNamespace:
            return SimpleNamespace(session=_Session())

        def __exit__(self, *_a: object) -> None:
            return None

    # Direct intent path without DB engine wiring.
    status = process_retrieval_intent(
        object(),
        SimpleNamespace(state_dir=Path(".")),
        intent_type="context.pack_build",
        payload={},
    )
    assert status == "unsupported_missing_operation"
