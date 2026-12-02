"""ReleaseManifest validation (D19-01)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentforge.contracts.operations import ReleaseManifest

_FORBIDDEN_PATH_FRAGMENTS = (
    ".agentforge",
    ".env",
    "credentials",
    "api-token",
    "private",
    "secret",
)


class ReleaseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_release_manifest(manifest: ReleaseManifest | dict[str, Any]) -> ReleaseManifest:
    parsed = (
        manifest
        if isinstance(manifest, ReleaseManifest)
        else ReleaseManifest.model_validate(manifest)
    )
    if not parsed.artifacts:
        raise ReleaseError("missing_artifacts", "release requires at least one artifact entry")
    for art in parsed.artifacts:
        name = art.filename.lower()
        for frag in _FORBIDDEN_PATH_FRAGMENTS:
            if frag in name:
                raise ReleaseError(
                    "forbidden_artifact",
                    f"artifact name must not include {frag}: {art.filename}",
                )
    if parsed.local_image_id and parsed.runner_image_digest:
        if parsed.local_image_id == parsed.runner_image_digest:
            raise ReleaseError(
                "image_identity_confused",
                "local image id must not be presented as registry digest",
            )
    return parsed


def assert_wheel_hash(*, path: Path, expected_sha256: str) -> str:
    import hashlib

    if not path.is_file():
        raise ReleaseError("artifact_missing", str(path))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected_sha256:
        raise ReleaseError(
            "hash_mismatch", f"{path.name}: expected {expected_sha256}, got {digest}"
        )
    return digest
