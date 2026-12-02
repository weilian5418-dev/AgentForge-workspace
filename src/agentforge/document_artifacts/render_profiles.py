"""Fixed renderer capability profiles (D13-08).

Host LibreOffice/Poppler presence is not a pinned Linux Runner environment.
Unpinned host fallback must report blocked/unsupported, not ready.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import Any

from agentforge.contracts.documents import RendererProfile
from agentforge.driver.binding import sha256_hex

DEFAULT_PROFILE_ID = "renderer-linux-lo-poppler-v1"
HOST_AUTHORIZED_PROFILE_ID = "renderer-host-authorized-v1"
UNPINNED_HOST_DIGEST = "sha256:unpinned-host-fallback"


@dataclass(frozen=True, slots=True)
class HostRendererProbe:
    libreoffice_path: str | None
    pdftoppm_path: str | None
    pdfinfo_path: str | None
    available: bool
    detail: str


def probe_host_renderer() -> HostRendererProbe:
    lo = shutil.which("soffice") or shutil.which("libreoffice")
    pdftoppm = shutil.which("pdftoppm")
    pdfinfo = shutil.which("pdfinfo")
    available = bool(lo and pdftoppm and pdfinfo)
    if available:
        detail = "host renderer tools present"
    else:
        missing = [
            name
            for name, path in (
                ("libreoffice", lo),
                ("pdftoppm", pdftoppm),
                ("pdfinfo", pdfinfo),
            )
            if path is None
        ]
        detail = "missing: " + ",".join(missing)
    return HostRendererProbe(lo, pdftoppm, pdfinfo, available, detail)


def default_renderer_profile(*, architecture: str = "x86_64") -> RendererProfile:
    # Placeholder digest until a pinned image is published for this environment.
    # Do not treat this as a ready Linux container profile.
    font_manifest = sha256_hex({"fonts": ["Microsoft YaHei", "Noto Sans CJK SC"], "version": "1"})
    export_options = sha256_hex({"dpi": 144, "format": "png", "singlefile": False})
    return RendererProfile(
        profile_id=DEFAULT_PROFILE_ID,
        version="1",
        image_digest=UNPINNED_HOST_DIGEST,
        libreoffice_version="host",
        poppler_version="host",
        font_manifest_hash=font_manifest,
        architecture="x86_64" if architecture not in {"aarch64", "arm64"} else "aarch64",
        locale="zh-CN",
        dpi=144,
        export_options_hash=export_options,
    )


def host_authorized_renderer_profile(*, architecture: str = "x86_64") -> RendererProfile:
    """Explicit high-risk host mode — not a pinned container claim."""
    base = default_renderer_profile(architecture=architecture)
    return RendererProfile(
        profile_id=HOST_AUTHORIZED_PROFILE_ID,
        version=base.version,
        image_digest=UNPINNED_HOST_DIGEST,
        libreoffice_version="host",
        poppler_version="host",
        font_manifest_hash=base.font_manifest_hash,
        architecture=base.architecture,
        locale=base.locale,
        dpi=base.dpi,
        export_options_hash=base.export_options_hash,
    )


def is_unpinned_host_profile(profile: RendererProfile) -> bool:
    return (
        profile.image_digest == UNPINNED_HOST_DIGEST
        or profile.libreoffice_version == "host"
        or profile.poppler_version == "host"
    )


def allows_host_render(profile: RendererProfile) -> bool:
    """Only the explicit host-authorized profile may run host subprocesses."""
    return profile.profile_id == HOST_AUTHORIZED_PROFILE_ID and is_unpinned_host_profile(profile)


def renderer_profile_hash(profile: RendererProfile) -> str:
    return sha256_hex(profile.profile_hash_payload)


def profile_status(profile: RendererProfile | None = None) -> dict[str, Any]:
    probe = probe_host_renderer()
    active = profile or default_renderer_profile()
    unpinned = is_unpinned_host_profile(active)
    if not probe.available:
        status = "unsupported"
        detail = probe.detail
    elif unpinned and active.profile_id == HOST_AUTHORIZED_PROFILE_ID:
        status = "host_authorized"
        detail = "explicit host fallback; not a pinned Runner digest"
    elif unpinned:
        # Default linux-named profile must not claim ready on host tools alone.
        status = "blocked"
        detail = "host_fallback_unpinned; pinned Runner digest required"
    else:
        status = "ready"
        detail = probe.detail
    return {
        "profileId": active.profile_id,
        "profileHash": renderer_profile_hash(active),
        "hostAvailable": probe.available,
        "hostDetail": detail,
        "status": status,
        "imageDigest": active.image_digest,
        "pinnedEnvironment": not unpinned,
    }
