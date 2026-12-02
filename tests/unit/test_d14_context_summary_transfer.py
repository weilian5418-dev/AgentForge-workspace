"""D14-12～14: context packs, extractive summaries, transfer binding."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentforge.contracts.retrieval import ContextPack, ReadScopeSpec, RetrievalActor
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.budgets import (
    ContextBudget,
    ContextItem,
    ContextPolicy,
    select_context_items,
)
from agentforge.retrieval.contexts import PackCandidate, build_context_pack
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.summaries import (
    SummaryError,
    build_extractive_summary,
    request_model_summary,
    validate_summary_sources,
)
from agentforge.retrieval.transfers import TransferError, validate_recipient_binding


def _sha(n: int = 0) -> str:
    return f"{n:064x}"


def test_mandatory_overflow_needs_input() -> None:
    items = [
        ContextItem(
            item_id="1",
            slice_ref="slc_m1",
            content_hash=_sha(1),
            text="x" * 2000,
            reason="contract",
            priority="mandatory",
        ),
        ContextItem(
            item_id="2",
            slice_ref="slc_m2",
            content_hash=_sha(2),
            text="y" * 2000,
            reason="risk",
            priority="mandatory",
        ),
    ]
    selection = select_context_items(
        items,
        ContextPolicy(),
        ContextBudget(max_pack_bytes=2500, reserve_bytes=100),
    )
    assert selection.status == "needs_input"
    assert selection.reason_code == "mandatory_exceeds_budget"


def test_optional_fits_after_mandatory() -> None:
    items = [
        ContextItem(
            item_id="1",
            slice_ref="slc_m1",
            content_hash=_sha(1),
            text="must",
            reason="contract",
            priority="mandatory",
        ),
        ContextItem(
            item_id="2",
            slice_ref="slc_o1",
            content_hash=_sha(2),
            text="optional evidence",
            reason="impl",
            priority="normal",
        ),
    ]
    selection = select_context_items(items, ContextPolicy(), ContextBudget(max_pack_bytes=4096))
    assert selection.status == "ready"
    assert len(selection.selected) == 2


def test_build_pack_recipient_intersection() -> None:
    builder = resolve_actor(actor_kind="user", principal_id="usr_dev", project_id="prj_1")
    recipient = resolve_actor(
        actor_kind="agent",
        principal_id="agt_test",
        project_id="prj_1",
        instance_id="ins_1",
        attempt_id="att_1",
        run_id="run_1",
    )
    builder_scope = resolve_effective_read_scope(
        actor=builder,
        work_package_scopes=[
            ReadScopeSpec(kind="file", path="src/a.py"),
            ReadScopeSpec(kind="file", path="src/b.py"),
        ],
        allowed_source_snapshot_ids=["rss_1"],
    )
    recipient_scope = resolve_effective_read_scope(
        actor=recipient,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    candidates = [
        PackCandidate(
            slice_ref="slc_a",
            content_hash=_sha(1),
            relative_path="src/a.py",
            text="def a(): pass",
            reason="impl",
            priority="high",
            source_snapshot_id="rss_1",
        ),
        PackCandidate(
            slice_ref="slc_b",
            content_hash=_sha(2),
            relative_path="src/b.py",
            text="def b(): pass",
            reason="other",
            priority="normal",
            source_snapshot_id="rss_1",
        ),
    ]
    result = build_context_pack(
        builder_scope=builder_scope,
        recipient=recipient,
        recipient_scope=recipient_scope,
        run_id="run_1",
        candidates=candidates,
        objective="verify idempotency",
    )
    assert result.pack is not None
    assert result.status == "ready"
    assert all(m.slice_ref == "slc_a" for m in result.pack.members)
    assert result.pack.recipient_actor.principal_id == "agt_test"


def test_different_recipient_cannot_reuse_pack_binding() -> None:
    pack = ContextPack(
        pack_id="pck_1",
        run_id="run_1",
        recipient_actor=RetrievalActor(
            actor_kind="agent",
            principal_id="agt_1",
            project_id="prj_1",
            instance_id="ins_1",
            attempt_id="att_1",
            run_id="run_1",
            assignment_version=1,
        ),
        source_versions_hash=_sha(3),
        policy_hash=_sha(4),
        pack_hash=_sha(5),
        created_at=datetime.now(UTC),
    )
    other = resolve_actor(
        actor_kind="agent",
        principal_id="agt_2",
        project_id="prj_1",
        instance_id="ins_2",
        attempt_id="att_2",
        run_id="run_1",
    )
    with pytest.raises(TransferError) as exc:
        validate_recipient_binding(pack, current_actor=other)
    assert exc.value.code == "recipient_mismatch"

    with pytest.raises(TransferError) as exc2:
        validate_recipient_binding(
            pack,
            current_actor=pack.recipient_actor,
            expected_assignment_version=2,
        )
    assert exc2.value.code == "assignment_changed"


def test_extractive_summary_requires_sources() -> None:
    pack = ContextPack(
        pack_id="pck_1",
        run_id="run_1",
        recipient_actor=RetrievalActor(
            actor_kind="user",
            principal_id="usr_1",
            project_id="prj_1",
        ),
        source_versions_hash=_sha(3),
        policy_hash=_sha(4),
        pack_hash=_sha(5),
        created_at=datetime.now(UTC),
    )
    card = build_extractive_summary(
        pack,
        selected_texts=[("slc_1", "contract", "接口要求 Idempotency-Key")],
        still_needed=["slc_tests"],
    )
    assert card.strategy == "extractive_v1"
    assert "Idempotency-Key" in card.known[0]
    validate_summary_sources(card, allowed_slice_refs={"slc_1"})
    with pytest.raises(SummaryError):
        validate_summary_sources(card, allowed_slice_refs={"slc_other"})


def test_model_summary_refuses_without_grant() -> None:
    pack = ContextPack(
        pack_id="pck_1",
        run_id="run_1",
        recipient_actor=RetrievalActor(
            actor_kind="user",
            principal_id="usr_1",
            project_id="prj_1",
        ),
        source_versions_hash=_sha(3),
        policy_hash=_sha(4),
        pack_hash=_sha(5),
        created_at=datetime.now(UTC),
    )
    with pytest.raises(SummaryError) as exc:
        request_model_summary(pack, grant=None)
    assert exc.value.code == "summary_grant_required"


def test_strict_token_without_counter_blocks() -> None:
    selection = select_context_items(
        [
            ContextItem(
                item_id="1",
                slice_ref="slc_1",
                content_hash=_sha(1),
                text="hi",
                reason="x",
                priority="normal",
            )
        ],
        ContextPolicy(),
        ContextBudget(token_limit=100, token_counter_version=None),
    )
    assert selection.status == "needs_input"
    assert selection.reason_code == "strict_token_bound_without_counter"


def test_byte_approx_counter_cannot_satisfy_strict_token_gate() -> None:
    # R10: approximation counters must fail closed under token_limit.
    selection = select_context_items(
        [
            ContextItem(
                item_id="1",
                slice_ref="slc_1",
                content_hash=_sha(1),
                text="x" * 100,
                reason="x",
                priority="mandatory",
            )
        ],
        ContextPolicy(),
        ContextBudget(token_limit=10_000, token_counter_version="byte-approx-v1"),
    )
    assert selection.status == "needs_input"
    assert selection.reason_code == "strict_token_bound_without_counter"
