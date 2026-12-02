"""D14 §20.1 fault-matrix negatives covered at unit level (D14-16)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentforge.contracts.retrieval import (
    ContextPack,
    ReadScopeSpec,
    RetrievalActor,
    SourceFileEntry,
)
from agentforge.retrieval.actors import RetrievalActorError, resolve_actor
from agentforge.retrieval.audit import build_query_audit, redact_for_log
from agentforge.retrieval.budgets import (
    ContextBudget,
    ContextItem,
    ContextPolicy,
    select_context_items,
)
from agentforge.retrieval.exclude import classify_file
from agentforge.retrieval.queries import search_paths
from agentforge.retrieval.rg_backend import build_literal_argv
from agentforge.retrieval.scopes import path_in_scopes, resolve_effective_read_scope
from agentforge.retrieval.sources import build_binding_hash
from agentforge.retrieval.summaries import SummaryError, request_model_summary


def _sha(n: int = 0) -> str:
    return f"{n:064x}"


def test_cross_role_path_search_no_leak() -> None:
    actor_a = resolve_actor(actor_kind="user", principal_id="usr_a", project_id="prj_1")
    scope_a = resolve_effective_read_scope(
        actor=actor_a,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    files = [
        SourceFileEntry(
            file_id="f_a",
            relative_path="src/a.py",
            content_hash=_sha(1),
            size=1,
            media_type="text/x-python",
        ),
        SourceFileEntry(
            file_id="f_b",
            relative_path="src/b.py",
            content_hash=_sha(2),
            size=1,
            media_type="text/x-python",
        ),
    ]
    result = search_paths(scope=scope_a, files=files, query="b.py")
    assert result.authorized_hit_count == 0
    assert result.hits == []


def test_user_cannot_spoof_agent_instance() -> None:
    with pytest.raises(RetrievalActorError) as exc:
        resolve_actor(
            actor_kind="user",
            principal_id="usr_1",
            project_id="prj_1",
            instance_id="ins_other",
        )
    assert exc.value.code == "actor_spoof_refused"


def test_prefix_directory_collision() -> None:
    scopes = [ReadScopeSpec(kind="directory", path="src/api")]
    assert path_in_scopes("src/api/handler.py", scopes)
    assert not path_in_scopes("src/api_keys/x.py", scopes)
    assert not path_in_scopes("src/api_keys.py", scopes)


def test_same_hash_different_project_binding() -> None:
    h = _sha(9)
    a = build_binding_hash(
        project_id="prj_a",
        source_kind="candidate",
        identity={"candidateId": "c1", "contentHash": h},
    )
    b = build_binding_hash(
        project_id="prj_b",
        source_kind="candidate",
        identity={"candidateId": "c1", "contentHash": h},
    )
    assert a != b


def test_rg_pre_is_literal_only() -> None:
    argv = build_literal_argv(
        rg_path=Path("rg"),
        query="--pre=evil.sh",
        paths=[Path("file_a")],
    )
    assert argv[argv.index("--") + 1] == "--pre=evil.sh"
    assert "--pre" not in argv[: argv.index("--")]


def test_secret_excluded_from_index_classification() -> None:
    assert classify_file(".env").excluded
    assert classify_file("id_rsa").excluded
    decision = classify_file("notes.txt", content=b"-----BEGIN RSA PRIVATE KEY-----\nabc")
    assert decision.excluded
    assert decision.reason_code == "secret_content_denied"


def test_mandatory_budget_needs_input() -> None:
    selection = select_context_items(
        [
            ContextItem(
                item_id="1",
                slice_ref="slc_1",
                content_hash=_sha(1),
                text="m" * 5000,
                reason="contract",
                priority="mandatory",
            )
        ],
        ContextPolicy(),
        ContextBudget(max_pack_bytes=1024, reserve_bytes=100),
    )
    assert selection.status == "needs_input"


def test_model_summary_needs_grant() -> None:
    pack = ContextPack(
        pack_id="pck_1",
        run_id="run_1",
        recipient_actor=RetrievalActor(actor_kind="user", principal_id="usr_1", project_id="prj_1"),
        source_versions_hash=_sha(1),
        policy_hash=_sha(2),
        pack_hash=_sha(3),
        created_at=datetime.now(UTC),
    )
    with pytest.raises(SummaryError) as exc:
        request_model_summary(pack, grant=None)
    assert exc.value.code == "summary_grant_required"


def test_audit_redacts_query_text() -> None:
    audit = build_query_audit(
        operation="search",
        actor_kind="user",
        principal_id="usr_1",
        project_id="prj_1",
        query="PASSWORD=hunter2",
        result_code="ok",
        authorized_hit_count=0,
    )
    dumped = audit.as_dict()
    assert "PASSWORD" not in str(dumped)
    assert dumped["queryDigest"] == hashlib.sha256(b"PASSWORD=hunter2").hexdigest()
    redacted = redact_for_log({"query": "secret", "mode": "literal", "preview": "x"})
    assert redacted["query"] == "<redacted>"
    assert redacted["preview"] == "<redacted>"
    assert redacted["mode"] == "literal"
