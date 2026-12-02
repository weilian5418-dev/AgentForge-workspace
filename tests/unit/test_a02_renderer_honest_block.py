"""A02: unpinned host renderer must not claim ready or silently run."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from agentforge.artifacts.store import ArtifactStore
from agentforge.document_artifacts.render_profiles import (
    UNPINNED_HOST_DIGEST,
    HostRendererProbe,
    default_renderer_profile,
    host_authorized_renderer_profile,
    profile_status,
)
from agentforge.document_artifacts.renderer import process_render, request_render


def _tools_present() -> HostRendererProbe:
    return HostRendererProbe(
        libreoffice_path="soffice",
        pdftoppm_path="pdftoppm",
        pdfinfo_path="pdfinfo",
        available=True,
        detail="host renderer tools present",
    )


def test_default_profile_status_blocked_when_host_tools_present() -> None:
    with patch(
        "agentforge.document_artifacts.render_profiles.probe_host_renderer",
        return_value=_tools_present(),
    ):
        status = profile_status(default_renderer_profile())
    assert status["status"] == "blocked"
    assert status["imageDigest"] == UNPINNED_HOST_DIGEST
    assert status["pinnedEnvironment"] is False


def test_host_authorized_profile_status() -> None:
    with patch(
        "agentforge.document_artifacts.render_profiles.probe_host_renderer",
        return_value=_tools_present(),
    ):
        status = profile_status(host_authorized_renderer_profile())
    assert status["status"] == "host_authorized"
    assert status["profileId"] == "renderer-host-authorized-v1"


def test_process_render_blocks_default_unpinned(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path / "store")
    pptx = b"fake-pptx"
    source_hash = store.put_bytes(pptx)
    op = request_render(
        state_root=tmp_path / "render",
        candidate_id="cand_test",
        source_hash=source_hash,
        bundle_hash=None,
        profile=default_renderer_profile(),
    )
    with patch(
        "agentforge.document_artifacts.renderer.subprocess.run",
        side_effect=AssertionError("host subprocess must not run for unpinned default"),
    ):
        report = process_render(op, store=store, pptx_bytes=pptx)
    assert report.status == "failed"
    assert report.error_code == "renderer_environment_unpinned"


def test_request_and_render_default_profile_blocked(tmp_path: Path) -> None:
    from agentforge.document_artifacts.service import DocumentArtifactService

    store = ArtifactStore(tmp_path / "store")
    service = DocumentArtifactService(store)
    content_hash = store.put_bytes(b"pptx-bytes")
    with patch(
        "agentforge.document_artifacts.renderer.subprocess.run",
        side_effect=AssertionError("must not spawn host renderer for default profile"),
    ):
        _op, report = service.request_and_render(
            state_root=tmp_path / "state",
            candidate_id="cand_svc",
            content_hash=content_hash,
        )
    assert report.status == "failed"
    assert report.error_code == "renderer_environment_unpinned"
