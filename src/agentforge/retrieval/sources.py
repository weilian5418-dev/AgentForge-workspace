"""Fixed source adapters — resolve real refs, never HEAD/live trees (D14-04)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from agentforge.contracts.common import dump_contract
from agentforge.contracts.retrieval import (
    RetrievalActor,
    SourceFileEntry,
    SourceSnapshot,
    SourceSnapshotKind,
)
from agentforge.driver.binding import sha256_hex


class SourceAdapterError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class FixedSourceDescriptor:
    source_kind: SourceSnapshotKind
    project_id: str
    source_ref: str
    binding_hash: str
    manifest_hash: str
    manifest_object_ref: str | None = None
    baseline_id: str | None = None
    candidate_id: str | None = None
    integration_version_id: str | None = None
    document_bundle_id: str | None = None
    upload_id: str | None = None
    workspace_id: str | None = None
    attempt_id: str | None = None
    execution_generation: int | None = None
    environment_id: str | None = None
    evidence_status: str = "not_verified"
    files: tuple[SourceFileEntry, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


class SourceAdapter(Protocol):
    kind: SourceSnapshotKind

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor: ...

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]: ...

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes: ...


def build_binding_hash(
    *,
    project_id: str,
    source_kind: str,
    identity: dict[str, Any],
) -> str:
    return sha256_hex(
        {
            "projectId": project_id,
            "sourceKind": source_kind,
            "identity": identity,
        }
    )


def build_manifest_hash(files: list[SourceFileEntry] | tuple[SourceFileEntry, ...]) -> str:
    payload = {
        "schemaVersion": "1",
        "files": [
            {
                "fileId": f.file_id,
                "relativePath": f.relative_path,
                "contentHash": f.content_hash,
                "size": f.size,
                "mediaType": f.media_type,
                "mode": f.mode,
            }
            for f in sorted(files, key=lambda x: x.relative_path)
        ],
    }
    return sha256_hex(payload)


class CandidateSourceAdapter:
    kind: SourceSnapshotKind = "candidate"

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        _ = store
        from agentforge.storage.models import ArtifactCandidateRow

        row = session.get(ArtifactCandidateRow, source_ref)
        if row is None:
            raise SourceAdapterError("source_not_found", f"candidate not found: {source_ref}")
        # Candidates may be project-scoped via run; refuse cross-project if attribute present.
        project_id = getattr(row, "project_id", None) or actor.project_id
        if project_id != actor.project_id:
            raise SourceAdapterError(
                "source_project_mismatch", "candidate belongs to another project"
            )
        content_hash = getattr(row, "content_hash", None) or getattr(row, "artifact_hash", None)
        if not content_hash:
            raise SourceAdapterError("source_incomplete", "candidate missing content hash")
        path = getattr(row, "relative_path", None) or getattr(row, "path", None) or "artifact.bin"
        media = getattr(row, "media_type", None) or "application/octet-stream"
        size = int(getattr(row, "size_bytes", None) or getattr(row, "byte_length", None) or 0)
        file_id = f"file_{content_hash[:16]}"
        entry = SourceFileEntry(
            file_id=file_id,
            relative_path=path,
            content_hash=content_hash,
            size=size,
            media_type=media,
        )
        files = (entry,)
        identity = {"candidateId": source_ref, "contentHash": content_hash}
        binding = build_binding_hash(
            project_id=actor.project_id, source_kind=self.kind, identity=identity
        )
        return FixedSourceDescriptor(
            source_kind=self.kind,
            project_id=actor.project_id,
            source_ref=source_ref,
            binding_hash=binding,
            manifest_hash=build_manifest_hash(files),
            candidate_id=source_ref,
            files=files,
            evidence_status="not_verified",
        )

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]:
        return list(descriptor.files)

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        entry = next((f for f in descriptor.files if f.file_id == file_id), None)
        if entry is None:
            raise SourceAdapterError("file_not_in_manifest", f"unknown fileId: {file_id}")
        if store is None:
            raise SourceAdapterError(
                "store_required", "object store required to read candidate bytes"
            )
        data = store.get_bytes(entry.content_hash)
        return bytes(data)


class IntegrationSourceAdapter:
    kind: SourceSnapshotKind = "integration"

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        from agentforge.storage.models import IntegrationVersionRow

        row = session.get(IntegrationVersionRow, source_ref)
        if row is None:
            raise SourceAdapterError(
                "source_not_found", f"integration version not found: {source_ref}"
            )
        # IntegrationVersionRow has run_id only — never fall back to actor.project_id (F03).
        from agentforge.storage.models import Run

        run = session.get(Run, row.run_id)
        if run is None:
            raise SourceAdapterError(
                "source_run_missing", f"integration version run not found: {row.run_id}"
            )
        if run.project_id != actor.project_id:
            raise SourceAdapterError(
                "source_project_mismatch", "integration version belongs to another project"
            )
        project_id = run.project_id
        content_hash = getattr(row, "content_hash", None)
        tree_hash = getattr(row, "tree_manifest_hash", None)
        if not content_hash or not tree_hash:
            raise SourceAdapterError("source_incomplete", "integration missing tree hashes")
        files: list[SourceFileEntry] = []
        if store is not None:
            from agentforge.integration.objects import load_tree

            tree = load_tree(store, content_hash, tree_hash)
            for path, entry in sorted(tree.items()):
                data = store.get_bytes(entry.content_hash)
                files.append(
                    SourceFileEntry(
                        file_id=f"file_{entry.content_hash[:16]}",
                        relative_path=path,
                        content_hash=entry.content_hash,
                        size=len(data),
                        media_type="application/octet-stream",
                        mode=entry.mode,
                    )
                )
        identity = {
            "integrationVersionId": source_ref,
            "contentHash": content_hash,
            "treeManifestHash": tree_hash,
        }
        binding = build_binding_hash(
            project_id=project_id, source_kind=self.kind, identity=identity
        )
        manifest_hash = build_manifest_hash(files) if files else tree_hash
        return FixedSourceDescriptor(
            source_kind=self.kind,
            project_id=project_id,
            source_ref=source_ref,
            binding_hash=binding,
            manifest_hash=manifest_hash,
            manifest_object_ref=content_hash,
            integration_version_id=source_ref,
            files=tuple(files),
            evidence_status="not_verified",
            extra={"treeManifestHash": tree_hash},
        )

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]:
        return list(descriptor.files)

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        entry = next((f for f in descriptor.files if f.file_id == file_id), None)
        if entry is None:
            raise SourceAdapterError("file_not_in_manifest", f"unknown fileId: {file_id}")
        if store is None:
            raise SourceAdapterError("store_required", "object store required")
        return bytes(store.get_bytes(entry.content_hash))


def _expand_bundle_files(row: Any, store: Any | None) -> list[SourceFileEntry]:
    """Expand DocumentBundle file list from stored identity JSON when available (R06)."""
    import json

    files: list[SourceFileEntry] = []
    payload: dict[str, Any] | None = None
    if store is not None:
        for ref in (row.manifest_object_ref, row.bundle_hash):
            if not ref:
                continue
            try:
                if store.has(ref):
                    payload = json.loads(store.get_bytes(ref).decode("utf-8"))
                    break
            except Exception:  # noqa: BLE001
                continue
    if payload and isinstance(payload.get("files"), list):
        for item in payload["files"]:
            content_hash = str(item.get("contentHash") or "")
            rel = str(item.get("relativePath") or "")
            if not content_hash or not rel:
                continue
            size = int(item.get("size") or 0)
            media = str(item.get("mediaType") or "application/octet-stream")
            if store is not None and store.has(content_hash) and size <= 0:
                try:
                    size = len(store.get_bytes(content_hash))
                except Exception:  # noqa: BLE001
                    size = 0
            files.append(
                SourceFileEntry(
                    file_id=f"file_{content_hash[:16]}",
                    relative_path=rel,
                    content_hash=content_hash,
                    size=size,
                    media_type=media,
                )
            )
    if files:
        return files
    # Fallback: entry object only, but keep a real relative path hint when present.
    entry_path = "document.md"
    if payload and payload.get("entryRelativePath"):
        entry_path = str(payload["entryRelativePath"])
    size = 0
    media = "text/markdown"
    if store is not None and store.has(row.entry_content_hash):
        try:
            data = store.get_bytes(row.entry_content_hash)
            size = len(data)
            if data[:2] == b"PK":
                media = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                entry_path = "deck.pptx"
        except Exception:  # noqa: BLE001
            pass
    return [
        SourceFileEntry(
            file_id=f"file_{row.entry_content_hash[:16]}",
            relative_path=entry_path,
            content_hash=row.entry_content_hash,
            size=size,
            media_type=media,
        )
    ]


class DocumentBundleSourceAdapter:
    kind: SourceSnapshotKind = "document_bundle"

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        from agentforge.storage.models import DocumentBundleRow

        row = session.get(DocumentBundleRow, source_ref)
        if row is None:
            raise SourceAdapterError("source_not_found", f"document bundle not found: {source_ref}")
        if row.project_id != actor.project_id:
            raise SourceAdapterError(
                "source_project_mismatch", "document bundle belongs to another project"
            )
        identity = {
            "documentBundleId": source_ref,
            "bundleHash": row.bundle_hash,
            "entryContentHash": row.entry_content_hash,
        }
        binding = build_binding_hash(
            project_id=actor.project_id, source_kind=self.kind, identity=identity
        )
        files = _expand_bundle_files(row, store)
        return FixedSourceDescriptor(
            source_kind=self.kind,
            project_id=actor.project_id,
            source_ref=source_ref,
            binding_hash=binding,
            manifest_hash=row.bundle_hash,
            manifest_object_ref=row.manifest_object_ref,
            document_bundle_id=source_ref,
            files=tuple(files),
            evidence_status="not_verified",
            extra={"sourceVersionsHash": row.source_versions_hash},
        )

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]:
        return list(descriptor.files)

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        entry = next((f for f in descriptor.files if f.file_id == file_id), None)
        if entry is None:
            raise SourceAdapterError("file_not_in_manifest", f"unknown fileId: {file_id}")
        if store is None:
            raise SourceAdapterError("store_required", "object store required")
        return bytes(store.get_bytes(entry.content_hash))


def _enumerate_git_commit(
    repo_root: Any,
    commit: str,
    store: Any,
    *,
    max_files: int = 2000,
    max_file_bytes: int = 2 * 1024 * 1024,
) -> list[SourceFileEntry]:
    """Enumerate a fixed commit tree into the object store (R06)."""
    import os
    import subprocess
    from pathlib import Path

    from agentforge.git.safe import git_executable, run_git

    repo = Path(repo_root)
    verify = run_git(repo, ["rev-parse", "--verify", f"{commit}^{{commit}}"])
    if verify.returncode != 0:
        raise SourceAdapterError("baseline_commit_missing", f"commit not in repo: {commit}")
    listed = run_git(repo, ["ls-tree", "-r", "--name-only", "-z", commit])
    if listed.returncode != 0:
        raise SourceAdapterError("baseline_list_failed", listed.stderr.strip() or "ls-tree failed")
    paths = [p for p in listed.stdout.split("\0") if p]
    if len(paths) > max_files:
        raise SourceAdapterError(
            "baseline_too_large",
            f"commit tree has {len(paths)} files; max={max_files}",
        )
    exe = git_executable()
    files: list[SourceFileEntry] = []
    for rel in paths:
        try:
            completed = subprocess.run(
                [exe, "-C", str(repo), "cat-file", "blob", f"{commit}:{rel}"],
                check=False,
                capture_output=True,
                timeout=30,
                env={k: v for k, v in os.environ.items() if k in {"PATH", "SYSTEMROOT", "WINDIR"}},
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SourceAdapterError("baseline_read_failed", f"{rel}: {exc}") from exc
        if completed.returncode != 0:
            continue
        data = completed.stdout or b""
        if len(data) > max_file_bytes:
            continue
        content_hash = store.put_bytes(data)
        media = "text/plain"
        lower = rel.casefold()
        if lower.endswith(".py"):
            media = "text/x-python"
        elif lower.endswith((".md", ".markdown")):
            media = "text/markdown"
        elif lower.endswith(".pptx"):
            media = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        files.append(
            SourceFileEntry(
                file_id=f"file_{content_hash[:16]}",
                relative_path=rel.replace("\\", "/"),
                content_hash=content_hash,
                size=len(data),
                media_type=media,
            )
        )
    return files


class BaselineSourceAdapter:
    kind: SourceSnapshotKind = "baseline"

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        from sqlalchemy import select

        from agentforge.storage.models import DirectoryGrantRow, ProjectBaselineRow

        row = session.get(ProjectBaselineRow, source_ref)
        if row is None:
            raise SourceAdapterError("source_not_found", f"baseline not found: {source_ref}")
        if row.project_id != actor.project_id:
            raise SourceAdapterError(
                "source_project_mismatch", "baseline belongs to another project"
            )
        commit = getattr(row, "git_commit", None)
        if not commit:
            raise SourceAdapterError("source_incomplete", "baseline missing fixed git_commit")
        identity = {
            "baselineId": source_ref,
            "gitCommit": commit,
            "manifestHash": getattr(row, "manifest_hash", None),
        }
        binding = build_binding_hash(
            project_id=actor.project_id, source_kind=self.kind, identity=identity
        )
        files: list[SourceFileEntry] = []
        if store is not None:
            grant = session.scalars(
                select(DirectoryGrantRow)
                .where(
                    DirectoryGrantRow.environment_id == row.environment_id,
                    DirectoryGrantRow.status == "active",
                )
                .limit(1)
            ).first()
            if grant is not None and grant.normalized_root:
                files = _enumerate_git_commit(grant.normalized_root, commit, store)
        manifest_hash = (
            build_manifest_hash(files)
            if files
            else sha256_hex({"gitCommit": commit, "baselineId": source_ref})
        )
        return FixedSourceDescriptor(
            source_kind=self.kind,
            project_id=actor.project_id,
            source_ref=source_ref,
            binding_hash=binding,
            manifest_hash=manifest_hash,
            baseline_id=source_ref,
            environment_id=getattr(row, "environment_id", None),
            files=tuple(files),
            evidence_status="not_verified",
            extra={"gitCommit": commit},
        )

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]:
        return list(descriptor.files)

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        entry = next((f for f in descriptor.files if f.file_id == file_id), None)
        if entry is None:
            raise SourceAdapterError("file_not_in_manifest", f"unknown fileId: {file_id}")
        if store is None:
            raise SourceAdapterError("store_required", "object store required")
        return bytes(store.get_bytes(entry.content_hash))


class WorkspacePointAdapter:
    """Live workspace: point read only — never claims a stable searchable tree."""

    kind: SourceSnapshotKind = "workspace_point"

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        source_ref: str,
        *,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        _ = session, store
        raise SourceAdapterError(
            "source_not_snapshotable",
            "live workspace cannot be indexed as a stable SourceSnapshot; "
            f"refused ref={source_ref} actor={actor.principal_id}",
        )

    def read_manifest(self, descriptor: FixedSourceDescriptor) -> list[SourceFileEntry]:
        _ = descriptor
        return []

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        _ = descriptor, file_id, store
        raise SourceAdapterError("source_not_snapshotable", "workspace point has no fixed tree")


class SourceRegistry:
    def __init__(self, adapters: dict[SourceSnapshotKind, SourceAdapter] | None = None) -> None:
        self._adapters = adapters or {}

    def register(self, adapter: SourceAdapter) -> None:
        self._adapters[adapter.kind] = adapter

    def resolve(
        self,
        session: Any,
        actor: RetrievalActor,
        *,
        kind: SourceSnapshotKind,
        source_ref: str,
        store: Any | None = None,
    ) -> FixedSourceDescriptor:
        adapter = self._adapters.get(kind)
        if adapter is None:
            raise SourceAdapterError("adapter_unavailable", f"no adapter for kind={kind}")
        return adapter.resolve(session, actor, source_ref, store=store)

    def read_object(
        self,
        descriptor: FixedSourceDescriptor,
        file_id: str,
        *,
        store: Any | None = None,
    ) -> bytes:
        adapter = self._adapters.get(descriptor.source_kind)
        if adapter is None:
            raise SourceAdapterError(
                "adapter_unavailable", f"no adapter for kind={descriptor.source_kind}"
            )
        return adapter.read_object(descriptor, file_id, store=store)

    def to_snapshot(
        self,
        descriptor: FixedSourceDescriptor,
        *,
        source_snapshot_id: str,
    ) -> SourceSnapshot:
        return SourceSnapshot(
            source_snapshot_id=source_snapshot_id,
            source_kind=descriptor.source_kind,
            project_id=descriptor.project_id,
            environment_id=descriptor.environment_id,
            baseline_id=descriptor.baseline_id,
            candidate_id=descriptor.candidate_id,
            integration_version_id=descriptor.integration_version_id,
            document_bundle_id=descriptor.document_bundle_id,
            upload_id=descriptor.upload_id,
            workspace_id=descriptor.workspace_id,
            attempt_id=descriptor.attempt_id,
            execution_generation=descriptor.execution_generation,
            manifest_object_ref=descriptor.manifest_object_ref,
            manifest_hash=descriptor.manifest_hash,
            source_binding_hash=descriptor.binding_hash,
            evidence_status=descriptor.evidence_status,  # type: ignore[arg-type]
            files=list(descriptor.files),
        )


def default_source_registry() -> SourceRegistry:
    registry = SourceRegistry()
    for adapter in (
        CandidateSourceAdapter(),
        IntegrationSourceAdapter(),
        DocumentBundleSourceAdapter(),
        BaselineSourceAdapter(),
        WorkspacePointAdapter(),
    ):
        registry.register(adapter)
    return registry


def dump_descriptor(descriptor: FixedSourceDescriptor) -> dict[str, Any]:
    return {
        "sourceKind": descriptor.source_kind,
        "projectId": descriptor.project_id,
        "sourceRef": descriptor.source_ref,
        "bindingHash": descriptor.binding_hash,
        "manifestHash": descriptor.manifest_hash,
        "files": [dump_contract(f) for f in descriptor.files],
    }
