"""D14-06～08: indexer staging/publish, rg literal, Python symbols."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentforge.contracts.retrieval import (
    ReadScopeSpec,
    RetrievalSearchRequest,
    SearchHit,
    SliceRange,
    SourceFileEntry,
)
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.indexer import (
    FileIndexRecord,
    IndexStaging,
    StagingManifest,
    build_staging_from_descriptor,
)
from agentforge.retrieval.queries import (
    MaterializedFile,
    run_authorized_literal_search,
    search_paths,
)
from agentforge.retrieval.ranking import rank_authorized_hits
from agentforge.retrieval.registry import default_parser_registry
from agentforge.retrieval.rg_backend import (
    build_literal_argv,
    parse_rg_json,
    parse_rg_json_line,
    resolve_rg_binary,
)
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.sources import FixedSourceDescriptor
from agentforge.retrieval.symbols import PythonSymbolExtractor, extract_symbols_for_path


def _sha(data: bytes | int = 0) -> str:
    if isinstance(data, int):
        return f"{data:064x}"
    return hashlib.sha256(data).hexdigest()


class _MemStore:
    def __init__(self, mapping: dict[str, bytes]) -> None:
        self._m = mapping

    def get_bytes(self, content_hash: str) -> bytes:
        return self._m[content_hash]


def test_staging_incomplete_not_ready(tmp_path: Path) -> None:
    staging = IndexStaging(tmp_path, "rop_test", claim_token="claim_test")
    staging.prepare()
    manifest = StagingManifest(
        operation_id="rop_test",
        source_id="rss_1",
        source_manifest_hash=_sha(1),
        eligible=2,
        scanned=1,
        indexed=1,
        complete=False,
        files=[
            FileIndexRecord(
                file_id="file_a",
                path="a.py",
                raw_hash=_sha(2),
                extracted_hash=_sha(3),
                encoding="utf-8",
                extractor_version="extract-utf8-v1",
                status="indexed",
            )
        ],
    )
    staging.write_manifest(manifest)
    loaded = staging.load_manifest()
    assert loaded.complete is False


def test_build_staging_excludes_secrets(tmp_path: Path) -> None:
    good = b"def ok():\n    return 1\n"
    secret = b"API_KEY=supersecretvalue123\n"
    files = (
        SourceFileEntry(
            file_id="file_good",
            relative_path="src/ok.py",
            content_hash=_sha(good),
            size=len(good),
            media_type="text/x-python",
        ),
        SourceFileEntry(
            file_id="file_env",
            relative_path=".env",
            content_hash=_sha(secret),
            size=len(secret),
            media_type="text/plain",
        ),
    )
    descriptor = FixedSourceDescriptor(
        source_kind="candidate",
        project_id="prj_1",
        source_ref="cand_1",
        binding_hash=_sha(9),
        manifest_hash=_sha(8),
        files=files,
    )
    store = _MemStore({_sha(good): good, _sha(secret): secret})
    staging, manifest = build_staging_from_descriptor(
        operation_id="rop_1",
        source_id="rss_1",
        descriptor=descriptor,
        store=store,
        staging_root=tmp_path,
        claim_token="claim_1",
    )
    assert manifest.complete is True
    assert manifest.indexed == 1
    assert manifest.excluded == 1
    assert any(f.exclusion_reason for f in manifest.files if f.path == ".env")
    assert (staging.text_dir / "file_good").is_file()


def test_publish_refuses_ready_when_incomplete(tmp_path: Path) -> None:
    staging = IndexStaging(tmp_path / "stage", "rop_x", claim_token="claim_x")
    staging.prepare()
    staging.write_manifest(
        StagingManifest(
            operation_id="rop_x",
            source_id="src_1",
            source_manifest_hash=_sha(1),
            eligible=2,
            scanned=1,
            complete=False,
            files=[],
        )
    )

    op = SimpleNamespace(
        id="rop_x",
        source_id="src_1",
        claim_token="tok",
        status="dispatching",
        result_generation_id=None,
        error_code=None,
        updated_at=None,
    )
    added: list[object] = []

    class Session:
        def get(self, model, key):  # noqa: ANN001
            if key == "rop_x":
                return op
            return None

        def add(self, obj):  # noqa: ANN001
            added.append(obj)

    from agentforge.retrieval import indexer as indexer_mod

    gen = indexer_mod.publish_index_generation(
        Session(),
        operation_id="rop_x",
        claim_token="tok",
        staging=staging,
        generations_root=tmp_path / "gens",
    )
    assert gen.status == "partial"
    assert op.status == "failed"
    assert not (tmp_path / "gens").exists() or not any((tmp_path / "gens").iterdir())


def test_rg_argv_treats_pre_as_literal() -> None:
    rg = Path("rg.exe")
    argv = build_literal_argv(
        rg_path=rg,
        query="--pre=evil",
        paths=[Path("a.txt")],
    )
    assert "--" in argv
    assert argv[argv.index("--") + 1] == "--pre=evil"
    assert "--pre" not in argv[: argv.index("--")]


def test_parse_rg_json_match_line() -> None:
    line = json.dumps(
        {
            "type": "match",
            "data": {
                "path": {"text": "file_a"},
                "line_number": 3,
                "absolute_offset": 10,
                "lines": {"text": "hello Idempotency-Key world\n"},
                "submatches": [{"start": 6, "end": 22}],
            },
        }
    ).encode()
    match = parse_rg_json_line(line)
    assert match is not None
    assert match.line_number == 3
    assert "Idempotency-Key" in (match.line_text or "")
    matches, truncated = parse_rg_json(line + b"\n")
    assert len(matches) == 1
    assert truncated is False


def test_path_search_no_leak_unauthorized() -> None:
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    files = [
        SourceFileEntry(
            file_id="f1",
            relative_path="src/a.py",
            content_hash=_sha(1),
            size=1,
            media_type="text/x-python",
        ),
        SourceFileEntry(
            file_id="f2",
            relative_path="src/secret.py",
            content_hash=_sha(2),
            size=1,
            media_type="text/x-python",
        ),
    ]
    result = search_paths(scope=scope, files=files, query="secret.py")
    assert result.authorized_hit_count == 0
    assert result.hits == []
    result2 = search_paths(scope=scope, files=files, query="a.py")
    assert result2.authorized_hit_count == 1
    assert result2.hits[0].relative_path == "src/a.py"


def test_literal_search_authorize_then_rg(tmp_path: Path) -> None:
    try:
        rg = resolve_rg_binary()
    except Exception:
        pytest.skip("rg not installed")

    text_a = "route uses Idempotency-Key header\n"
    text_b = "unrelated content\n"
    path_a = tmp_path / "file_a"
    path_b = tmp_path / "file_b"
    path_a.write_text(text_a, encoding="utf-8")
    path_b.write_text(text_b, encoding="utf-8")

    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    files = [
        MaterializedFile("file_a", "src/a.py", _sha(text_a.encode()), path_a),
        MaterializedFile("file_b", "src/b.py", _sha(text_b.encode()), path_b),
    ]
    req = RetrievalSearchRequest.model_validate(
        {"sourceSnapshotId": "rss_1", "query": "Idempotency-Key", "limit": 10}
    )
    result = run_authorized_literal_search(scope=scope, request=req, files=files, rg_path=rg)
    assert result.authorized_hit_count >= 1
    assert all(h.relative_path == "src/a.py" for h in result.hits)
    assert not any(h.relative_path == "src/b.py" for h in result.hits)


def test_rank_prefers_exact_path() -> None:
    hits = [
        SearchHit(
            slice_ref="slc_1",
            file_id="f1",
            relative_path="pkg/util.py",
            content_hash=_sha(1),
            range=SliceRange(unit="byte", start=0, end=1),
            preview="util helper",
        ),
        SearchHit(
            slice_ref="slc_2",
            file_id="f2",
            relative_path="util.py",
            content_hash=_sha(2),
            range=SliceRange(unit="byte", start=0, end=1),
            preview="util",
        ),
    ]
    ranked = rank_authorized_hits(hits, query="util.py", limit=2)
    assert ranked[0].relative_path == "util.py"


def test_python_ast_symbols_and_syntax_error() -> None:
    src = (
        b"import os\n"
        b"class Order:\n"
        b"    def place(self):\n"
        b"        return 1\n"
        b"def helper():\n"
        b"    pass\n"
    )
    result = PythonSymbolExtractor().extract(src)
    assert result.parse_status == "ok"
    names = {s.name for s in result.symbols}
    assert {"Order", "place", "helper", "os"} <= names
    nested = [s for s in result.symbols if s.name == "place"][0]
    assert nested.parent_symbol_key == "Order"

    bad = PythonSymbolExtractor().extract(b"def (\n")
    assert bad.parse_status == "syntax_error"
    assert bad.quality == "text_only"
    assert bad.symbols == ()


def test_js_grammar_unavailable() -> None:
    reg = default_parser_registry()
    assert reg.capability("javascript").status == "unavailable"
    result = extract_symbols_for_path("src/app.js", b"function x() {}", registry=reg)
    assert result.parse_status == "unavailable"
    assert result.reason_code == "grammar_not_installed"


def test_unicode_symbol_offsets() -> None:
    src = "# 注释\ndef 你好():\n    return '😀'\n".encode()
    result = PythonSymbolExtractor().extract(src)
    assert result.parse_status == "ok"
    sym = next(s for s in result.symbols if s.name == "你好")
    assert sym.start_byte is not None and sym.end_byte is not None
    assert src[sym.start_byte : sym.end_byte].decode("utf-8").startswith("def 你好")
