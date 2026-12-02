"""A05: formal search returns hits from ready generation materialization."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentforge.contracts.retrieval import ReadScopeSpec, RetrievalSearchRequest
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.indexer import load_materialized_files_for_generation, safe_internal_name
from agentforge.retrieval.queries import (
    MaterializedFile,
    run_authorized_literal_search,
    search_paths,
)
from agentforge.retrieval.rg_backend import resolve_rg_binary
from agentforge.retrieval.scopes import resolve_effective_read_scope


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_literal_search_hits_from_materialized_files(tmp_path: Path) -> None:
    try:
        resolve_rg_binary()
    except Exception:
        pytest.skip("rg not installed")

    text = "alpha add returns sum\n"
    file_id = "file_alpha"
    internal = tmp_path / "text" / safe_internal_name(file_id)
    internal.parent.mkdir(parents=True)
    internal.write_text(text, encoding="utf-8")
    files = [
        MaterializedFile(
            file_id=file_id,
            relative_path="alpha/add.py",
            content_hash=_sha(text),
            internal_path=internal,
        )
    ]
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="directory", path="alpha")],
        allowed_source_snapshot_ids=["rss_test"],
    )
    result = run_authorized_literal_search(
        scope=scope,
        request=RetrievalSearchRequest.model_validate(
            {
                "sourceSnapshotId": "rss_test",
                "mode": "literal",
                "query": "returns sum",
                "limit": 10,
            }
        ),
        files=files,
    )
    assert result.authorized_hit_count >= 1
    assert any(h.relative_path == "alpha/add.py" for h in result.hits)


def test_path_search_hits_from_index_rows() -> None:
    files = [
        MaterializedFile(
            file_id="file_beta",
            relative_path="beta/mul.py",
            content_hash=_sha("mul"),
            internal_path=Path("."),
        )
    ]
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="directory", path="beta")],
        allowed_source_snapshot_ids=["rss_test"],
    )
    result = search_paths(scope=scope, files=files, query="mul.py", limit=5)
    assert result.authorized_hit_count == 1
    assert result.hits[0].relative_path == "beta/mul.py"


def test_load_materialized_files_for_generation(tmp_path: Path) -> None:
    gen_id = "rgen_test"
    root = tmp_path / gen_id
    text_dir = root / "text"
    text_dir.mkdir(parents=True)
    fid = "file_x"
    (text_dir / safe_internal_name(fid)).write_text("hello\n", encoding="utf-8")
    row = SimpleNamespace(
        file_id=fid,
        path="src/x.py",
        extracted_hash=_sha("hello\n"),
        raw_hash=_sha("hello\n"),
        status="indexed",
    )

    class _Session:
        def scalars(self, _q):  # noqa: ANN001
            return SimpleNamespace(all=lambda: [row])

    loaded = load_materialized_files_for_generation(
        _Session(),
        generation_id=gen_id,
        materialization_ref=str(root),
    )
    assert len(loaded) == 1
    assert loaded[0].relative_path == "src/x.py"
