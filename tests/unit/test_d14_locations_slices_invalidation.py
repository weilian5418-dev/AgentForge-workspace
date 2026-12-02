"""D14-09～11: document locations, slice read, incremental invalidation."""

from __future__ import annotations

import hashlib

import pytest

from agentforge.contracts.retrieval import ReadScopeSpec, SliceRange, SourceFileEntry
from agentforge.retrieval.actors import resolve_actor
from agentforge.retrieval.extracts import extract_markdown_sections, extract_pptx_structured
from agentforge.retrieval.invalidation import (
    diff_source_manifests,
    invalidate_dependents,
    reuse_unchanged_extraction,
    revalidate_cached_result,
)
from agentforge.retrieval.locations import (
    extract_markdown_section_slices,
    map_document_location,
)
from agentforge.retrieval.scopes import resolve_effective_read_scope
from agentforge.retrieval.slices import (
    SliceDescriptor,
    SliceError,
    clear_slice_store,
    issue_slice_ref,
    normalize_range,
    read_slice,
)


def _sha(data: bytes | int = 0) -> str:
    if isinstance(data, int):
        return f"{data:064x}"
    return hashlib.sha256(data).hexdigest()


class _MemStore:
    def __init__(self, mapping: dict[str, bytes]) -> None:
        self._m = mapping

    def get_bytes(self, content_hash: str) -> bytes:
        return self._m[content_hash]


@pytest.fixture(autouse=True)
def _clear_slices() -> None:
    clear_slice_store()


def test_markdown_section_slices_preserve_lines() -> None:
    raw = "# 概述\n\n正文段落\n\n## 步骤\n\n```python\nprint(1)\n```\n".encode()
    slices, err = extract_markdown_section_slices(raw)
    assert err is None
    assert any(s.kind == "heading" and s.title and "概述" in s.title for s in slices)
    extract = extract_markdown_sections(raw)
    assert extract.quality == "text_only"
    assert extract.evidence_visual == "not_run"
    loc = map_document_location(media_hint="text/markdown", raw=raw, line=1)
    assert loc.kind == "markdown_body"
    assert loc.start_byte == 0
    assert loc.evidence_visual == "not_run"


def test_crlf_chinese_slice_range() -> None:
    raw = "# 接口\r\ndef 幂等键():\r\n    return '完成🙂'\r\n".encode()
    actual, fragment, truncated = normalize_range(
        raw,
        SliceRange(unit="line", start=2, end=3, start_line=2, end_line=3),
        budget=8192,
    )
    assert truncated is False
    text = fragment.decode("utf-8")
    assert text.startswith("def 幂等键")
    assert "完成🙂" in text
    assert actual.unit == "byte"


def test_read_slice_reauth_and_hash_guard() -> None:
    raw = b"line1\nline2 secret-free\nline3\n"
    digest = _sha(raw)
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    desc = SliceDescriptor(
        schema_version="1",
        source_snapshot_id="rss_1",
        source_binding_hash=_sha(1),
        file_id="file_a",
        relative_path="src/a.py",
        content_hash=digest,
        range=SliceRange(unit="line", start=1, end=2, start_line=1, end_line=2),
        extractor_version="extract-utf8-v1",
    )
    ref = issue_slice_ref(desc)
    assert issue_slice_ref(desc) == ref  # stable re-issue

    result = read_slice(
        scope=scope,
        slice_ref=ref,
        store=_MemStore({digest: raw}),
        current_binding_hash=_sha(1),
    )
    assert "line1" in (result.slice.text or "")
    assert result.current_task_consumable is True

    with pytest.raises(SliceError) as exc:
        read_slice(
            scope=scope,
            slice_ref=ref,
            store=_MemStore({digest: raw}),
            current_binding_hash=_sha(2),
        )
    assert exc.value.code == "stale_for_current_binding"

    with pytest.raises(SliceError) as exc2:
        read_slice(
            scope=scope,
            slice_ref=ref,
            store=_MemStore({digest: b"tampered-different-bytes-xxxxx"}),
        )
    assert exc2.value.code == "source_integrity_failed"


def test_read_slice_denies_out_of_scope_path() -> None:
    raw = b"x = 1\n"
    digest = _sha(raw)
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="src/a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    ref = issue_slice_ref(
        SliceDescriptor(
            schema_version="1",
            source_snapshot_id="rss_1",
            source_binding_hash=_sha(1),
            file_id="file_b",
            relative_path="src/b.py",
            content_hash=digest,
            range=SliceRange(unit="byte", start=0, end=len(raw)),
            extractor_version="extract-utf8-v1",
        )
    )
    with pytest.raises(SliceError) as exc:
        read_slice(scope=scope, slice_ref=ref, store=_MemStore({digest: raw}))
    assert exc.value.code == "path_denied"


def test_secret_file_slice_denied_even_if_ref_exists() -> None:
    raw = b"PASSWORD=hunter2secret\n"
    digest = _sha(raw)
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path=".env")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    ref = issue_slice_ref(
        SliceDescriptor(
            schema_version="1",
            source_snapshot_id="rss_1",
            source_binding_hash=_sha(1),
            file_id="file_env",
            relative_path=".env",
            content_hash=digest,
            range=SliceRange(unit="byte", start=0, end=len(raw)),
            extractor_version="extract-utf8-v1",
        )
    )
    with pytest.raises(SliceError) as exc:
        read_slice(scope=scope, slice_ref=ref, store=_MemStore({digest: raw}))
    assert exc.value.code == "secret_policy_denied"


def test_manifest_diff_and_reuse() -> None:
    old = [
        SourceFileEntry(
            file_id="f1",
            relative_path="a.py",
            content_hash=_sha(1),
            size=1,
            media_type="text/x-python",
        ),
        SourceFileEntry(
            file_id="f2",
            relative_path="b.py",
            content_hash=_sha(2),
            size=1,
            media_type="text/x-python",
        ),
    ]
    new = [
        SourceFileEntry(
            file_id="f1",
            relative_path="a.py",
            content_hash=_sha(1),
            size=1,
            media_type="text/x-python",
        ),
        SourceFileEntry(
            file_id="f3",
            relative_path="c.py",
            content_hash=_sha(2),
            size=1,
            media_type="text/x-python",
        ),
    ]
    diff = diff_source_manifests(old, new, extractor_version="e1", policy_hash="p1")
    assert any(d.path == "a.py" and d.kind == "unchanged" for d in diff.unchanged)
    # Same bytes at new path → path_rebound; old path not listed as plain removed.
    assert any(
        d.path == "c.py" and d.kind == "renamed" and d.old_path == "b.py" for d in diff.path_rebound
    )
    assert not any(d.path == "b.py" for d in diff.removed)

    decisions = reuse_unchanged_extraction(
        diff,
        previous_extractor_version="e1",
        current_extractor_version="e1",
        previous_policy_hash="p1",
        current_policy_hash="p1",
    )
    by_path = {d.path: d for d in decisions}
    assert by_path["a.py"].reuse is True
    assert by_path["c.py"].reuse is False
    assert by_path["c.py"].reason_code == "path_rebound"

    tightened = reuse_unchanged_extraction(
        diff,
        previous_extractor_version="e1",
        current_extractor_version="e1",
        previous_policy_hash="p1",
        current_policy_hash="p2",
        secret_policy_tightened=True,
    )
    assert all(not d.reuse for d in tightened if d.path == "a.py")


def test_revalidate_cached_result() -> None:
    raw = b"print('ok')\n"
    ok, reason = revalidate_cached_result(
        relative_path="a.py",
        content_hash=_sha(raw),
        raw=raw,
        cached_policy_version="secret-policy-v1",
        current_policy_version="secret-policy-v1",
    )
    assert ok is True
    assert reason is None

    ok2, reason2 = revalidate_cached_result(
        relative_path="a.py",
        content_hash=_sha(raw),
        raw=raw,
        cached_policy_version="secret-policy-v1",
        current_policy_version="secret-policy-v2",
    )
    assert ok2 is False
    assert reason2 == "secret_policy_version_changed"


def test_empty_byte_range_is_path_locator_not_full_read() -> None:
    raw = b"PASSWORD=synthetic-secret-for-test\nsafe\n"
    digest = _sha(raw)
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="config.ini")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    ref = issue_slice_ref(
        SliceDescriptor(
            schema_version="1",
            source_snapshot_id="rss_1",
            source_binding_hash=_sha(1),
            file_id="file_cfg",
            relative_path="config.ini",
            content_hash=digest,
            range=SliceRange(unit="byte", start=0, end=0),
            extractor_version="path-v1",
        )
    )
    with pytest.raises(SliceError) as exc:
        read_slice(
            scope=scope,
            slice_ref=ref,
            store=_MemStore({digest: raw}),
            current_binding_hash=_sha(1),
        )
    assert exc.value.code == "path_locator_only"


def test_read_without_current_binding_not_consumable() -> None:
    raw = b"ok\n"
    digest = _sha(raw)
    actor = resolve_actor(actor_kind="user", principal_id="usr_1", project_id="prj_1")
    scope = resolve_effective_read_scope(
        actor=actor,
        work_package_scopes=[ReadScopeSpec(kind="file", path="a.py")],
        allowed_source_snapshot_ids=["rss_1"],
    )
    ref = issue_slice_ref(
        SliceDescriptor(
            schema_version="1",
            source_snapshot_id="rss_1",
            source_binding_hash=_sha(1),
            file_id="file_a",
            relative_path="a.py",
            content_hash=digest,
            range=SliceRange(unit="byte", start=0, end=len(raw)),
            extractor_version="extract-utf8-v1",
        )
    )
    result = read_slice(scope=scope, slice_ref=ref, store=_MemStore({digest: raw}))
    assert result.current_task_consumable is False


def test_unknown_generation_invalidation_affects_zero_packs() -> None:
    """R07: generation-only invalidation with no matching deps must not touch packs."""

    class _Pack:
        def __init__(self, pack_id: str) -> None:
            self.id = pack_id
            self.status = "ready"

    packs = {"pck_1": _Pack("pck_1"), "pck_2": _Pack("pck_2")}

    class _Dep:
        dependent_kind = "context_pack"
        dependent_id = "pck_1"
        source_id = "source1"
        content_hash = None
        contract_hash = "gen_real"

    class _Session:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self, statement: object) -> object:
            # Mirror R07 filter: generation id compares to contract_hash only.
            text = str(statement)
            rows = list(self._rows)
            if (
                "context_dependencies.contract_hash" in text.replace('"', "").replace("`", "")
                or "contract_hash" in text
            ):
                if "generation-that-has-no-dependencies" in text:
                    rows = [
                        r
                        for r in rows
                        if getattr(r, "contract_hash", None)
                        == "generation-that-has-no-dependencies"
                    ]

            class _Result:
                def all(self_inner: object) -> list[object]:
                    return list(rows)

            return _Result()

        def get(self, _model: object, key: str) -> object | None:
            return packs.get(key)

    result = invalidate_dependents(
        _Session([_Dep()]),
        generation_id="generation-that-has-no-dependencies",
    )
    assert result.invalidated_ids == ()
    assert packs["pck_1"].status == "ready"
    assert packs["pck_2"].status == "ready"


def test_pptx_bad_zip_unavailable() -> None:
    structured = extract_pptx_structured(b"not-a-zip")
    assert structured["quality"] == "unavailable"
    assert structured["reason_code"] == "pptx_package_not_clean"
    assert structured["evidence_visual"] in {"not_run", "unavailable"}


def test_pptx_location_never_claims_visual() -> None:
    loc = map_document_location(
        media_hint="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        raw=b"",
        page_index=1,
        shape_id="shape-1",
    )
    assert loc.kind == "pptx_shape"
    assert loc.page_index == 1
    assert loc.evidence_visual == "not_run"
