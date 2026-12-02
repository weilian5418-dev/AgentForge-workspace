"""Document artifact domain bridge (D13)."""

from __future__ import annotations

from typing import Any

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.documents import (
    DocumentBundle,
    DocumentCheckOutcome,
    MarkdownResourcesConfig,
    MarkdownSourcesConfig,
    MarkdownStructureConfig,
    PptxContentConfig,
    PptxLayoutConfig,
    PptxPackageConfig,
    PptxRenderConfig,
)
from agentforge.document_artifacts.bundle import build_document_bundle
from agentforge.document_artifacts.layout import check_render_layout
from agentforge.document_artifacts.markdown_checks import check_markdown_structure_config
from agentforge.document_artifacts.markdown_preview import MarkdownPreview, render_safe_preview
from agentforge.document_artifacts.markdown_resources import (
    check_markdown_resources,
    check_markdown_sources,
)
from agentforge.document_artifacts.pptx_checks import check_pptx_content, check_pptx_package
from agentforge.document_artifacts.pptx_generation import (
    SlideDeckSpec,
    generate_pptx,
    readback_verify,
)
from agentforge.document_artifacts.render_profiles import (
    default_renderer_profile,
    profile_status,
)
from agentforge.document_artifacts.renderer import (
    RenderOperation,
    RenderReport,
    process_render,
    request_render,
)


class DocumentArtifactService:
    def __init__(self, store: ArtifactStore) -> None:
        self.store = store

    def build_bundle(self, **kwargs: Any) -> DocumentBundle:
        return build_document_bundle(store=self.store, **kwargs)

    def check_markdown_structure(
        self, content_hash: str, config: MarkdownStructureConfig, *, source_path: str
    ) -> DocumentCheckOutcome:
        return check_markdown_structure_config(
            self.store.get_bytes(content_hash), config, source_path=source_path
        )

    def check_markdown_resources(
        self,
        content_hash: str,
        bundle: DocumentBundle,
        config: MarkdownResourcesConfig,
    ) -> DocumentCheckOutcome:
        return check_markdown_resources(
            self.store.get_bytes(content_hash),
            bundle,
            config,
            source_path=bundle.entry_relative_path,
        )

    def check_markdown_sources(
        self, bundle: DocumentBundle, config: MarkdownSourcesConfig
    ) -> DocumentCheckOutcome:
        return check_markdown_sources(bundle, config, store=self.store)

    def preview_markdown(self, content_hash: str, *, source_path: str) -> MarkdownPreview:
        return render_safe_preview(self.store.get_bytes(content_hash), source_path=source_path)

    def check_pptx_package(
        self, content_hash: str, config: PptxPackageConfig
    ) -> DocumentCheckOutcome:
        return check_pptx_package(self.store.get_bytes(content_hash), config)

    def check_pptx_content(
        self, content_hash: str, config: PptxContentConfig
    ) -> DocumentCheckOutcome:
        return check_pptx_content(self.store.get_bytes(content_hash), config)

    def generate_deck(self, spec: SlideDeckSpec) -> tuple[str, dict[str, Any]]:
        data, meta = generate_pptx(spec)
        content_hash = self.store.put_bytes(data)
        return content_hash, {
            **meta.model_dump(mode="json", by_alias=True),
            "readback": readback_verify(data, spec),
        }

    def request_and_render(
        self,
        *,
        state_root: Any,
        candidate_id: str,
        content_hash: str,
        bundle_hash: str | None = None,
        config: PptxRenderConfig | None = None,
    ) -> tuple[RenderOperation, RenderReport]:
        from agentforge.document_artifacts.render_profiles import host_authorized_renderer_profile

        # Default linux-named profile is blocked (unpinned). Explicit host mode only when
        # config.renderer_profile_id names the host-authorized profile.
        requested = getattr(config, "renderer_profile_id", None) if config is not None else None
        if requested == "renderer-host-authorized-v1":
            profile = host_authorized_renderer_profile()
        else:
            profile = default_renderer_profile()
        op = request_render(
            state_root=state_root,
            candidate_id=candidate_id,
            source_hash=content_hash,
            bundle_hash=bundle_hash,
            profile=profile,
        )
        report = process_render(op, store=self.store, pptx_bytes=self.store.get_bytes(content_hash))
        return op, report

    def check_layout(
        self, report: RenderReport, config: PptxLayoutConfig | None = None
    ) -> DocumentCheckOutcome:
        return check_render_layout(report, self.store, config)

    def renderer_status(self) -> dict[str, Any]:
        return profile_status()
