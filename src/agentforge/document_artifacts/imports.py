"""Import stopped workspace / upload bytes into fixed DocumentBundle inputs (D13)."""

from __future__ import annotations

from pathlib import Path

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.documents import DocumentBundle
from agentforge.document_artifacts.bundle import (
    BundleBuildError,
    BundleFileInput,
    build_document_bundle,
)
from agentforge.runner.paths import RunnerPathError, resolve_under_workspace, resolve_workspace_root


def import_workspace_entry(
    *,
    store: ArtifactStore,
    project_id: str,
    run_id: str,
    entry_candidate_id: str,
    contract_hash: str,
    workspace_root: str | Path,
    entry_relative_path: str,
    extra_relative_paths: list[str] | None = None,
    approved_scopes: list[str] | None = None,
    media_type: str = "application/octet-stream",
    authorize_object: object | None = None,
) -> DocumentBundle:
    try:
        root = resolve_workspace_root(str(workspace_root))
        entry = resolve_under_workspace(root, entry_relative_path)
    except RunnerPathError as exc:
        raise BundleBuildError(exc.code, exc.message) from exc
    if not entry.is_file():
        raise BundleBuildError("not_a_file", f"Entry is not a file: {entry_relative_path}")

    paths = [entry_relative_path, *(extra_relative_paths or [])]
    files: list[BundleFileInput] = []
    for rel in paths:
        try:
            src = resolve_under_workspace(root, rel)
        except RunnerPathError as exc:
            raise BundleBuildError(exc.code, exc.message) from exc
        if not src.is_file():
            raise BundleBuildError("not_a_file", f"Missing file: {rel}")
        content_hash = store.put_file(src)
        suffix = Path(rel).suffix.casefold()
        guessed = {
            ".md": "text/markdown",
            ".markdown": "text/markdown",
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
        }.get(suffix, media_type)
        files.append(BundleFileInput(rel, content_hash, guessed))

    entry_hash = next(f.content_hash for f in files if f.relative_path == entry_relative_path)
    scopes = approved_scopes or [str(Path(entry_relative_path).parent).replace("\\", "/") + "/"]
    return build_document_bundle(
        store=store,
        project_id=project_id,
        run_id=run_id,
        entry_candidate_id=entry_candidate_id,
        entry_content_hash=entry_hash,
        entry_relative_path=entry_relative_path,
        contract_hash=contract_hash,
        approved_scopes=scopes,
        files=files,
        authorize_object=authorize_object,  # type: ignore[arg-type]
    )


def import_bytes(
    *,
    store: ArtifactStore,
    project_id: str,
    run_id: str,
    entry_candidate_id: str,
    contract_hash: str,
    relative_path: str,
    data: bytes,
    media_type: str,
    approved_scopes: list[str] | None = None,
    authorize_object: object | None = None,
) -> DocumentBundle:
    content_hash = store.put_bytes(data)
    scopes = approved_scopes or [str(Path(relative_path).parent).replace("\\", "/") + "/"]
    return build_document_bundle(
        store=store,
        project_id=project_id,
        run_id=run_id,
        entry_candidate_id=entry_candidate_id,
        entry_content_hash=content_hash,
        entry_relative_path=relative_path,
        contract_hash=contract_hash,
        approved_scopes=scopes if scopes != ["./"] else [relative_path],
        files=[BundleFileInput(relative_path, content_hash, media_type)],
        authorize_object=authorize_object,  # type: ignore[arg-type]
    )
