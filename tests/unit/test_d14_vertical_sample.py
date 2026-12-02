"""Mini vertical path over retrieval fixtures (offline, no D10 release loop)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from agentforge.contracts.retrieval import ReadScopeSpec, SourceFileEntry
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.budgets import ContextBudget
from agentforge.retrieval.contexts import PackCandidate, build_context_pack
from agentforge.retrieval.exclude import classify_file
from agentforge.retrieval.queries import search_paths
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.summaries import build_extractive_from_pack_result
from agentforge.retrieval.symbols import extract_symbols_for_path

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "retrieval"


def _files() -> list[SourceFileEntry]:
    entries: list[SourceFileEntry] = []
    for path in [
        "src/api.py",
        "src/service.py",
        "tests/test_order.py",
        "README.zh.md",
        "fake-secret.env",
    ]:
        raw = (ROOT / path).read_bytes()
        entries.append(
            SourceFileEntry(
                file_id=f"file_{hashlib.sha256(path.encode()).hexdigest()[:16]}",
                relative_path=path,
                content_hash=hashlib.sha256(raw).hexdigest(),
                size=len(raw),
                media_type="text/plain",
            )
        )
    return entries


def test_sample_secret_excluded() -> None:
    assert classify_file(
        "fake-secret.env", content=(ROOT / "fake-secret.env").read_bytes()
    ).excluded


def test_developer_finds_service_tester_does_not() -> None:
    roles = json.loads((ROOT / "roles.json").read_text(encoding="utf-8"))
    files = _files()

    dev = resolve_actor(actor_kind="user", principal_id="dev", project_id="prj_sample")
    tester = resolve_actor(
        actor_kind="agent",
        principal_id="tester",
        project_id="prj_sample",
        instance_id="ins_t",
        attempt_id="att_t",
        run_id="run_sample",
    )
    dev_scope = resolve_effective_read_scope(
        actor=dev,
        work_package_scopes=[ReadScopeSpec.model_validate(s) for s in roles["developer"]["scopes"]],
        allowed_source_snapshot_ids=["rss_sample"],
    )
    test_scope = resolve_effective_read_scope(
        actor=tester,
        work_package_scopes=[ReadScopeSpec.model_validate(s) for s in roles["tester"]["scopes"]],
        allowed_source_snapshot_ids=["rss_sample"],
    )

    dev_hits = search_paths(scope=dev_scope, files=files, query="service.py")
    assert any(h.relative_path == "src/service.py" for h in dev_hits.hits)

    tester_hits = search_paths(scope=test_scope, files=files, query="service.py")
    assert tester_hits.authorized_hit_count == 0

    # Secret path never appears for either role path search by basename alone if out of scope.
    secret_hits = search_paths(scope=dev_scope, files=files, query="fake-secret.env")
    # Developer scopes don't include fake-secret.env file grant.
    assert secret_hits.authorized_hit_count == 0


def test_api_symbols_and_tester_pack() -> None:
    raw = (ROOT / "src/api.py").read_bytes()
    symbols = extract_symbols_for_path("src/api.py", raw)
    assert symbols.parse_status == "ok"
    assert any(s.name == "create_order" for s in symbols.symbols)

    roles = json.loads((ROOT / "roles.json").read_text(encoding="utf-8"))
    builder = resolve_actor(actor_kind="user", principal_id="dev", project_id="prj_sample")
    recipient = resolve_actor(
        actor_kind="agent",
        principal_id="tester",
        project_id="prj_sample",
        instance_id="ins_t",
        attempt_id="att_t",
        run_id="run_sample",
    )
    builder_scope = resolve_effective_read_scope(
        actor=builder,
        work_package_scopes=[ReadScopeSpec.model_validate(s) for s in roles["developer"]["scopes"]],
        allowed_source_snapshot_ids=["rss_sample"],
    )
    recipient_scope = resolve_effective_read_scope(
        actor=recipient,
        work_package_scopes=[ReadScopeSpec.model_validate(s) for s in roles["tester"]["scopes"]],
        allowed_source_snapshot_ids=["rss_sample"],
    )
    api_text = raw.decode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    result = build_context_pack(
        builder_scope=builder_scope,
        recipient=recipient,
        recipient_scope=recipient_scope,
        run_id="run_sample",
        objective="验证已放行订单接口的幂等行为",
        budget=ContextBudget(max_pack_bytes=8192),
        candidates=[
            PackCandidate(
                slice_ref="slc_api",
                content_hash=digest,
                relative_path="src/api.py",
                text=api_text,
                reason="interface",
                priority="mandatory",
                source_snapshot_id="rss_sample",
            ),
            PackCandidate(
                slice_ref="slc_svc",
                content_hash=hashlib.sha256(b"svc").hexdigest(),
                relative_path="src/service.py",
                text="def place(): ...",
                reason="impl",
                priority="normal",
                source_snapshot_id="rss_sample",
            ),
        ],
    )
    assert result.pack is not None
    assert all(m.slice_ref == "slc_api" for m in result.pack.members)
    card = build_extractive_from_pack_result(result)
    assert (
        "Idempotency-Key" in " ".join(card.known)
        or "idempotency" in " ".join(card.known).casefold()
    )
