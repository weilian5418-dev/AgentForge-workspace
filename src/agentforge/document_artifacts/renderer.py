"""PPTX render coordinator: request → process → reconcile (D13-08)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.documents import RendererProfile
from agentforge.document_artifacts.render_profiles import (
    default_renderer_profile,
    probe_host_renderer,
    renderer_profile_hash,
)

RenderOpStatus = Literal[
    "accepted",
    "prepared",
    "dispatching",
    "succeeded",
    "failed",
    "unknown",
    "canceled",
]


@dataclass
class RenderPageImage:
    page_index: int
    image_hash: str
    width: int
    height: int


@dataclass
class RenderReport:
    operation_id: str
    status: RenderOpStatus
    source_hash: str
    bundle_hash: str | None
    render_profile_hash: str
    pdf_hash: str | None = None
    page_set_hash: str | None = None
    pages: list[RenderPageImage] = field(default_factory=list)
    message: str = ""
    error_code: str | None = None


@dataclass
class RenderOperation:
    operation_id: str
    candidate_id: str
    source_hash: str
    bundle_hash: str | None
    request_hash: str
    profile: RendererProfile
    status: RenderOpStatus
    claim_token: str
    output_dir: Path


def _request_hash(
    *,
    source_hash: str,
    bundle_hash: str | None,
    profile_hash: str,
    candidate_id: str,
) -> str:
    payload = {
        "candidateId": candidate_id,
        "sourceHash": source_hash,
        "bundleHash": bundle_hash,
        "profileHash": profile_hash,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def request_render(
    *,
    state_root: Path,
    candidate_id: str,
    source_hash: str,
    bundle_hash: str | None = None,
    profile: RendererProfile | None = None,
) -> RenderOperation:
    active = profile or default_renderer_profile()
    profile_hash = renderer_profile_hash(active)
    operation_id = f"rdr_{uuid.uuid4().hex[:16]}"
    claim = uuid.uuid4().hex
    out = state_root / "render" / candidate_id / operation_id
    out.mkdir(parents=True, exist_ok=False)
    return RenderOperation(
        operation_id=operation_id,
        candidate_id=candidate_id,
        source_hash=source_hash,
        bundle_hash=bundle_hash,
        request_hash=_request_hash(
            source_hash=source_hash,
            bundle_hash=bundle_hash,
            profile_hash=profile_hash,
            candidate_id=candidate_id,
        ),
        profile=active,
        status="accepted",
        claim_token=claim,
        output_dir=out,
    )


def process_render(
    operation: RenderOperation,
    *,
    store: ArtifactStore,
    pptx_bytes: bytes,
    timeout_seconds: int = 120,
) -> RenderReport:
    from agentforge.document_artifacts.render_profiles import (
        allows_host_render,
        is_unpinned_host_profile,
    )

    probe = probe_host_renderer()
    profile_hash = renderer_profile_hash(operation.profile)
    if is_unpinned_host_profile(operation.profile) and not allows_host_render(operation.profile):
        return RenderReport(
            operation_id=operation.operation_id,
            status="failed",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            message="unpinned host fallback blocked; use pinned Runner or explicit host-authorized profile",
            error_code="renderer_environment_unpinned",
        )
    if not probe.available:
        return RenderReport(
            operation_id=operation.operation_id,
            status="failed",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            message=probe.detail,
            error_code="renderer_unavailable",
        )
    if hashlib.sha256(pptx_bytes).hexdigest() != operation.source_hash:
        return RenderReport(
            operation_id=operation.operation_id,
            status="failed",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            message="source hash mismatch",
            error_code="source_mismatch",
        )

    operation.status = "dispatching"
    scratch = Path(tempfile.mkdtemp(prefix="af-render-", dir=str(operation.output_dir)))
    try:
        pptx_path = scratch / "input.pptx"
        pptx_path.write_bytes(pptx_bytes)
        pdf_path = scratch / "output.pdf"
        assert probe.libreoffice_path is not None
        lo = subprocess.run(
            [
                probe.libreoffice_path,
                "--headless",
                "--nologo",
                "--nolockcheck",
                "--convert-to",
                "pdf",
                "--outdir",
                str(scratch),
                str(pptx_path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        produced = scratch / "input.pdf"
        if lo.returncode != 0 or not produced.is_file():
            return RenderReport(
                operation_id=operation.operation_id,
                status="failed",
                source_hash=operation.source_hash,
                bundle_hash=operation.bundle_hash,
                render_profile_hash=profile_hash,
                message=f"libreoffice failed: {lo.stderr[-500:]}",
                error_code="libreoffice_failed",
            )
        produced.replace(pdf_path)
        pdf_bytes = pdf_path.read_bytes()
        pdf_hash = store.put_bytes(pdf_bytes)

        assert probe.pdfinfo_path is not None
        info = subprocess.run(
            [probe.pdfinfo_path, str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        page_count = 0
        for line in info.stdout.splitlines():
            if line.lower().startswith("pages:"):
                page_count = int(line.split(":", 1)[1].strip())
                break
        if page_count < 1:
            return RenderReport(
                operation_id=operation.operation_id,
                status="failed",
                source_hash=operation.source_hash,
                bundle_hash=operation.bundle_hash,
                render_profile_hash=profile_hash,
                pdf_hash=pdf_hash,
                message="pdfinfo missing page count",
                error_code="pdfinfo_failed",
            )

        assert probe.pdftoppm_path is not None
        # Full page set — never -singlefile for multi-page acceptance.
        prefix = scratch / "page"
        ppm = subprocess.run(
            [
                probe.pdftoppm_path,
                "-png",
                "-r",
                str(operation.profile.dpi),
                str(pdf_path),
                str(prefix),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if ppm.returncode != 0:
            return RenderReport(
                operation_id=operation.operation_id,
                status="failed",
                source_hash=operation.source_hash,
                bundle_hash=operation.bundle_hash,
                render_profile_hash=profile_hash,
                pdf_hash=pdf_hash,
                message=f"pdftoppm failed: {ppm.stderr[-500:]}",
                error_code="pdftoppm_failed",
            )
        pages: list[RenderPageImage] = []
        for index in range(1, page_count + 1):
            # pdftoppm uses page-1.png, page-2.png, ... with zero padding depending on version.
            candidates = [
                scratch / f"page-{index}.png",
                scratch / f"page-{index:02d}.png",
                scratch / f"page-{index:03d}.png",
            ]
            image_path = next((p for p in candidates if p.is_file()), None)
            if image_path is None:
                return RenderReport(
                    operation_id=operation.operation_id,
                    status="failed",
                    source_hash=operation.source_hash,
                    bundle_hash=operation.bundle_hash,
                    render_profile_hash=profile_hash,
                    pdf_hash=pdf_hash,
                    message=f"missing page image {index}",
                    error_code="page_image_missing",
                )
            raw = image_path.read_bytes()
            image_hash = store.put_bytes(raw)
            width, height = _png_size(raw)
            pages.append(
                RenderPageImage(
                    page_index=index,
                    image_hash=image_hash,
                    width=width,
                    height=height,
                )
            )
            shutil.copy2(image_path, operation.output_dir / f"page-{index}.png")

        page_set_hash = hashlib.sha256(
            json.dumps(
                [{"pageIndex": p.page_index, "imageHash": p.image_hash} for p in pages],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return RenderReport(
            operation_id=operation.operation_id,
            status="succeeded",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            pdf_hash=pdf_hash,
            page_set_hash=page_set_hash,
            pages=pages,
            message=f"rendered {len(pages)} pages",
        )
    except subprocess.TimeoutExpired:
        return RenderReport(
            operation_id=operation.operation_id,
            status="unknown",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            message="renderer timed out; requires reconciliation",
            error_code="renderer_timeout",
        )
    except Exception as exc:  # noqa: BLE001
        return RenderReport(
            operation_id=operation.operation_id,
            status="failed",
            source_hash=operation.source_hash,
            bundle_hash=operation.bundle_hash,
            render_profile_hash=profile_hash,
            message=f"{type(exc).__name__}: {exc}",
            error_code="renderer_error",
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def reconcile_render(report: RenderReport) -> RenderReport:
    """Idempotent finalize: unknown stays unknown until operator/recovery decides."""
    if report.status != "unknown":
        return report
    return report


def _png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return 0, 0
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height
