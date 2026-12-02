"""D13-04..09: resources, preview, PPTX package/content/generation, layout."""

from __future__ import annotations

import io

from PIL import Image

from agentforge.artifacts.store import ArtifactStore
from agentforge.artifacts.validators import default_registry
from agentforge.contracts.documents import (
    MarkdownResourcesConfig,
    MarkdownSourcesConfig,
    PptxContentConfig,
    PptxPackageConfig,
)
from agentforge.document_artifacts.bundle import BundleFileInput, build_document_bundle
from agentforge.document_artifacts.layout import check_page_layout
from agentforge.document_artifacts.markdown_preview import (
    preview_contains_script,
    render_safe_preview,
)
from agentforge.document_artifacts.markdown_resources import (
    check_markdown_resources,
    check_markdown_sources,
)
from agentforge.document_artifacts.pptx_checks import check_pptx_content, check_pptx_package
from agentforge.document_artifacts.pptx_generation import (
    SlideDeckSpec,
    SlideSpec,
    generate_pptx,
    readback_verify,
)
from agentforge.document_artifacts.pptx_package import inspect_pptx_package
from agentforge.document_artifacts.render_profiles import profile_status


def _png(
    color: tuple[int, int, int] = (240, 240, 240), size: tuple[int, int] = (320, 180)
) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_resources_offline_external_and_js_rejected(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    text = "# 概述\n\nSee [x](https://example.com) and [bad](javascript:alert(1))\n"
    h = store.put_bytes(text.encode())
    bundle = build_document_bundle(
        store=store,
        project_id="proj_1",
        run_id="run_1",
        entry_candidate_id="cand_1",
        entry_content_hash=h,
        entry_relative_path="docs/a.md",
        contract_hash="a" * 64,
        approved_scopes=["docs/"],
        files=[BundleFileInput("docs/a.md", h, "text/markdown")],
        authorize_object=lambda _p, x: store.has(x),
    )
    outcome = check_markdown_resources(
        text.encode(),
        bundle,
        MarkdownResourcesConfig(external_link_policy="offline"),
    )
    codes = {f.code for f in outcome.findings}
    assert "markdown_dangerous_scheme" in codes
    assert "external_link_not_checked" in codes
    assert outcome.status == "failed"


def test_resources_path_escape_rejected(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    text = "# 概述\n\n![](../../etc/passwd)\n"
    h = store.put_bytes(text.encode())
    bundle = build_document_bundle(
        store=store,
        project_id="proj_1",
        run_id="run_1",
        entry_candidate_id="cand_1",
        entry_content_hash=h,
        entry_relative_path="docs/a.md",
        contract_hash="a" * 64,
        approved_scopes=["docs/"],
        files=[BundleFileInput("docs/a.md", h, "text/markdown")],
        authorize_object=lambda _p, x: store.has(x),
    )
    outcome = check_markdown_resources(
        text.encode(),
        bundle,
        MarkdownResourcesConfig(),
    )
    assert outcome.status == "failed"
    assert any("path_escape" in f.code or "escape" in f.message for f in outcome.findings)


def test_preview_has_no_script() -> None:
    preview = render_safe_preview(b"# Hi\n\n<script>alert(1)</script>\n")
    assert not preview_contains_script(preview)
    assert "<script" not in preview.html.casefold() or "rejected" in preview.html.casefold()


def test_sources_require_mapping(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    h = store.put_bytes("# 概述\n".encode())
    bundle = build_document_bundle(
        store=store,
        project_id="proj_1",
        run_id="run_1",
        entry_candidate_id="cand_1",
        entry_content_hash=h,
        entry_relative_path="docs/a.md",
        contract_hash="a" * 64,
        approved_scopes=["docs/"],
        files=[BundleFileInput("docs/a.md", h, "text/markdown")],
        authorize_object=lambda _p, x: store.has(x),
    )
    outcome = check_markdown_sources(bundle, MarkdownSourcesConfig(require_source_mapping=True))
    assert outcome.status == "failed"
    assert any(f.code == "markdown_sources_missing" for f in outcome.findings)


def test_pptx_generate_chinese_notes_table_image_and_checks(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    spec = SlideDeckSpec.model_validate(
        {
            "title": "演示",
            "slides": [
                {
                    "title": "概述",
                    "bullets": ["第一点", "第二点"],
                    "notes": "中文备注一",
                    "table": {"rows": [["列A", "列B"], ["1", "2"]]},
                    "imagePng": None,
                },
                {
                    "title": "实施",
                    "bullets": ["步骤"],
                    "notes": "中文备注二",
                },
                {
                    "title": "结果",
                    "bullets": ["通过"],
                    "notes": "中文备注三",
                    "imagePng": _png(),
                },
            ],
        }
    )
    # imagePng as bytes via SlideSpec construction for third slide
    slides = [
        SlideSpec(title="概述", bullets=["第一点"], notes="中文备注一"),
        SlideSpec(title="实施", bullets=["步骤"], notes="中文备注二"),
        SlideSpec(title="结果", bullets=["通过"], notes="中文备注三", image_png=_png()),
    ]
    from agentforge.document_artifacts.pptx_generation import SlideTableSpec

    slides[0] = SlideSpec(
        title="概述",
        bullets=["第一点", "第二点"],
        notes="中文备注一",
        table=SlideTableSpec(rows=[["列A", "列B"], ["1", "2"]]),
    )
    spec = SlideDeckSpec(title="演示", slides=slides)
    data, meta = generate_pptx(spec)
    assert meta.slide_count == 3
    store.put_bytes(data)
    pkg = check_pptx_package(data, PptxPackageConfig())
    assert pkg.status == "passed"
    content = check_pptx_content(
        data,
        PptxContentConfig(min_slides=3, max_slides=3, require_titles=True, require_notes=True),
    )
    assert content.status == "passed"
    readback = readback_verify(data, spec)
    assert readback["titlesMatch"] is True
    assert readback["notesMatch"] is True


def test_pptx_bad_zip_fails() -> None:
    report = inspect_pptx_package(b"not-a-zip")
    assert report.status == "failed"
    outcome = check_pptx_package(b"not-a-zip", PptxPackageConfig())
    assert outcome.status == "failed"


def test_layout_blank_page_finding() -> None:
    findings = check_page_layout(_png((255, 255, 255)), page_index=1)
    assert any(f.code == "pptx_page_blank" for f in findings)


def test_registry_pptx_package_runs(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    slides = [
        SlideSpec(title="概述", bullets=["a"], notes="n1"),
        SlideSpec(title="细节", bullets=["b"], notes="n2"),
    ]
    data, _meta = generate_pptx(SlideDeckSpec(title="t", slides=slides))
    h = store.put_bytes(data)
    validator = default_registry().get("pptx_package", "1")
    outcome = validator.run(
        store=store,
        content_hash=h,
        meta={
            "kind": "pptx",
            "config": {"schemaVersion": "1", "permittedFeaturesProfile": "pptx-safe-v1"},
        },
    )
    assert outcome.status == "passed"
    assert outcome.config_hash


def test_renderer_profile_status_shape() -> None:
    status = profile_status()
    assert "status" in status
    # Unpinned host fallback must not claim ready even when tools exist.
    assert status["status"] in {"ready", "unsupported", "blocked", "host_authorized"}
    if status.get("imageDigest") == "sha256:unpinned-host-fallback":
        assert status["status"] in {"blocked", "unsupported", "host_authorized"}
        assert status.get("pinnedEnvironment") is False
