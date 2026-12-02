"""D14-01～05: contracts, scopes, sources, exclude, offsets."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.export import SCHEMA_MODELS
from agentforge.contracts.retrieval import (
    ContextPack,
    EffectiveReadScope,
    IndexGeneration,
    ReadScopeSpec,
    RetrievalActor,
    RetrievalSearchRequest,
    SourceSnapshot,
    SummaryCard,
)
from agentforge.retrieval.actors import RetrievalActorError, resolve_actor
from agentforge.retrieval.exclude import apply_index_exclusion, classify_file
from agentforge.retrieval.extracts import decode_text_profile, extract_markdown_sections
from agentforge.retrieval.offsets import build_offset_map
from agentforge.retrieval.scopes import (
    ScopeError,
    authorize_fragment_read,
    authorize_search_scope,
    path_in_scopes,
    resolve_effective_read_scope,
)
from agentforge.retrieval.sources import (
    SourceAdapterError,
    WorkspacePointAdapter,
    build_binding_hash,
    default_source_registry,
)


def _sha(n: int = 0) -> str:
    return f"{n:064x}"


def test_schema_version_bumped_for_retrieval() -> None:
    assert SCHEMA_VERSION == "1.16"
    for name in (
        "source-snapshot.schema.json",
        "index-generation.schema.json",
        "effective-read-scope.schema.json",
        "retrieval-search-request.schema.json",
        "search-result.schema.json",
        "retrieved-slice.schema.json",
        "context-pack.schema.json",
        "summary-card.schema.json",
    ):
        assert name in SCHEMA_MODELS


def test_source_snapshot_rejects_missing_identity() -> None:
    with pytest.raises(ValidationError):
        SourceSnapshot(
            source_snapshot_id="rss_1",
            source_kind="candidate",
            project_id="prj_1",
            manifest_hash=_sha(1),
            source_binding_hash=_sha(2),
        )


def test_search_request_rejects_actor_fields() -> None:
    req = RetrievalSearchRequest.model_validate(
        {
            "sourceSnapshotId": "rss_abc",
            "query": "Idempotency-Key",
        }
    )
    dumped = req.model_dump(by_alias=True)
    assert "actorId" not in dumped
    assert "isTrusted" not in dumped
    with pytest.raises(ValidationError):
        RetrievalSearchRequest.model_validate(
            {
                "sourceSnapshotId": "rss_abc",
                "query": "x",
                "isTrusted": True,
            }
        )


def test_read_scope_file_vs_directory() -> None:
    file_scope = ReadScopeSpec(kind="file", path="src/api.py")
    dir_scope = ReadScopeSpec(kind="directory", path="src/api")
    assert str(dir_scope.path).endswith("/")
    assert path_in_scopes("src/api.py", [file_scope])
    assert not path_in_scopes("src/api_keys.py", [file_scope])
    assert path_in_scopes("src/api/handler.py", [dir_scope])
    assert not path_in_scopes("src/api_keys/x.py", [dir_scope])
    assert not path_in_scopes("src/api_keys.py", [dir_scope])


def test_legacy_relative_path_is_exact_file_only() -> None:
    actor = resolve_actor(
        actor_kind="user",
        principal_id="usr_1",
        project_id="prj_1",
    )
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=["src/api.py"],
    )
    assert scope.scopes[0].kind == "file"
    assert path_in_scopes("src/api.py", scope.scopes)
    assert not path_in_scopes("src/api/extra.py", scope.scopes)


def test_authorize_search_path_filter_cannot_expand() -> None:
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    effective = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    with pytest.raises(ScopeError, match="outside grant") as exc:
        authorize_search_scope(
            effective,
            source_snapshot_id="rss_1",
            path_filter=["b.py"],
        )
    assert exc.value.code == "path_filter_denied"


def test_authorize_fragment_hash_mismatch() -> None:
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    effective = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    with pytest.raises(ScopeError, match="does not match") as exc:
        authorize_fragment_read(
            effective,
            source_snapshot_id="rss_1",
            relative_path="a.py",
            content_hash=_sha(1),
            expected_content_hash=_sha(2),
        )
    assert exc.value.code == "hash_mismatch"


def test_agent_actor_requires_bindings() -> None:
    with pytest.raises(RetrievalActorError):
        resolve_actor(
            actor_kind="agent",
            principal_id="agt_1",
            project_id="prj_1",
        )
    actor = resolve_actor(
        actor_kind="agent",
        principal_id="agt_1",
        project_id="prj_1",
        instance_id="ins_1",
        attempt_id="att_1",
    )
    assert actor.actor_kind == "agent"


def test_user_cannot_spoof_instance_without_attempt() -> None:
    with pytest.raises(RetrievalActorError, match="borrow an instance") as exc:
        resolve_actor(
            actor_kind="user",
            principal_id="usr_1",
            project_id="prj_1",
            instance_id="ins_1",
        )
    assert exc.value.code == "actor_spoof_refused"


def test_workspace_point_not_snapshotable() -> None:
    adapter = WorkspacePointAdapter()
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    with pytest.raises(SourceAdapterError) as exc:
        adapter.resolve(None, actor, "ws_live")
    assert exc.value.code == "source_not_snapshotable"


def test_candidate_adapter_pins_content_hash() -> None:
    registry = default_source_registry()
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    row = SimpleNamespace(
        project_id="prj_1",
        content_hash=_sha(9),
        relative_path="src/order.py",
        media_type="text/x-python",
        size_bytes=12,
    )
    session = SimpleNamespace(get=lambda _cls, _id: row)
    descriptor = registry.resolve(session, actor, kind="candidate", source_ref="cand_1")
    assert descriptor.candidate_id == "cand_1"
    assert descriptor.files[0].content_hash == _sha(9)
    binding = build_binding_hash(
        project_id="prj_1",
        source_kind="candidate",
        identity={"candidateId": "cand_1", "contentHash": _sha(9)},
    )
    assert descriptor.binding_hash == binding


def test_exclude_env_and_secrets() -> None:
    assert classify_file(".env").excluded
    assert classify_file("config/secrets/token.txt").excluded
    assert classify_file("id_rsa").excluded
    assert classify_file("app.py", content=b"-----BEGIN RSA PRIVATE KEY-----\nxxx").excluded
    assert not classify_file("src/app.py", content=b"print('hi')").excluded
    decision = apply_index_exclusion(".env.example")
    assert decision.excluded
    assert decision.reason_code == "env_example_requires_explicit_allow"


def test_decode_utf8_strict_and_offsets_cjk() -> None:
    raw = "你好\r\n世界😀\n".encode()
    extract = decode_text_profile(raw)
    assert extract.quality == "complete"
    assert "你好" in extract.text
    offsets = build_offset_map(raw)
    assert offsets.line_for_byte(0) == 1
    start, end = offsets.byte_range_for_lines(2, 2)
    assert raw[start:end].decode("utf-8").startswith("世界")
    bad = decode_text_profile(b"\xff\xfe", encoding="utf-8")
    assert bad.quality == "unavailable"
    latin = decode_text_profile(b"abc", encoding="latin-1")
    assert latin.reason_code == "encoding_not_registered"
    md = extract_markdown_sections("# 标题\n正文".encode())
    assert md.quality == "text_only"
    assert md.evidence_status == "not_verified"


def test_context_pack_and_summary_card_roundtrip() -> None:
    actor = RetrievalActor(
        actor_kind="agent",
        principal_id="agt_1",
        project_id="prj_1",
        instance_id="ins_1",
        attempt_id="att_1",
        run_id="run_1",
    )
    now = datetime.now(UTC)
    pack = ContextPack(
        pack_id="pck_1",
        run_id="run_1",
        recipient_actor=actor,
        source_versions_hash=_sha(3),
        policy_hash=_sha(4),
        pack_hash=_sha(5),
        created_at=now,
    )
    card = SummaryCard(
        summary_id="sum_1",
        pack_id=pack.pack_id,
        strategy="extractive_v1",
        strategy_version="1",
        summary_hash=_sha(6),
        source_digest=_sha(7),
        known=["接口需要 Idempotency-Key"],
        uncertain=["上游超时策略未确认"],
        still_needed=["读取 tests/test_order.py"],
        coverage={"quality": "partial", "evidenceStatus": "not_verified"},
    )
    assert card.strategy == "extractive_v1"
    gen = IndexGeneration(
        generation_id="rgn_1",
        source_snapshot_id="rss_1",
        source_manifest_hash=_sha(1),
        extractor_profile_hash=_sha(2),
        parser_profile_hash=_sha(3),
        index_policy_hash=_sha(4),
        status="ready",
        coverage={"quality": "complete"},
    )
    assert gen.status == "ready"
    scope = EffectiveReadScope(
        actor=actor,
        scopes=[ReadScopeSpec(kind="directory", path="src/")],
        scope_hash=_sha(8),
    )
    assert scope.scopes[0].kind == "directory"
