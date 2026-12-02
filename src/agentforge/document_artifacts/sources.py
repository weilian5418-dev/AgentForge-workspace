"""SourceRef authorization and hash checks (D13; indexing is D14)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.documents import SourceRef

AuthorizeObject = Callable[[str, str], bool]


class SourceAccessError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_source_refs(
    refs: Sequence[SourceRef],
    *,
    project_id: str,
    store: ArtifactStore,
    authorize_object: AuthorizeObject | None = None,
) -> None:
    seen: set[str] = set()
    for ref in refs:
        if ref.source_id in seen:
            raise SourceAccessError("duplicate_source", f"duplicate sourceId: {ref.source_id}")
        seen.add(ref.source_id)
        if ref.project_id != project_id:
            raise SourceAccessError(
                "cross_project_source",
                f"source {ref.source_id} belongs to another project",
            )
        if authorize_object is not None and not authorize_object(project_id, ref.content_hash):
            raise SourceAccessError(
                "source_unauthorized",
                f"source content not authorized: {ref.source_id}",
            )
        if not store.has(ref.content_hash):
            raise SourceAccessError(
                "source_missing",
                f"source content object missing: {ref.source_id}",
            )
        data = store.get_bytes(ref.content_hash)
        # get_bytes already verifies stored hash; keep explicit for clarity at call sites.
        if len(data) == 0 and ref.kind != "web_snapshot":
            # Empty file is allowed as a declared object; web snapshots need body via snapshot.
            pass
        if ref.kind == "web_snapshot":
            if ref.snapshot_object_hash is None:
                raise SourceAccessError(
                    "snapshot_required",
                    f"web_snapshot requires snapshotObjectHash: {ref.source_id}",
                )
            if authorize_object is not None and not authorize_object(
                project_id, ref.snapshot_object_hash
            ):
                raise SourceAccessError(
                    "snapshot_unauthorized",
                    f"web snapshot not authorized: {ref.source_id}",
                )
            if not store.has(ref.snapshot_object_hash):
                raise SourceAccessError(
                    "snapshot_missing",
                    f"web snapshot object missing: {ref.source_id}",
                )
            store.get_bytes(ref.snapshot_object_hash)
