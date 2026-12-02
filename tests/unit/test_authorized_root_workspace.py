"""authorized_root binds execution to the user-selected grant directory."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agentforge.contracts.git_workspaces import PrepareWorktreeRequest
from agentforge.git.service import GitWorkspaceError, GitWorkspaceService
from agentforge.storage.models import GitWorkspaceRow


class _Mem:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.store: dict[tuple[type, object], object] = {}

    def add(self, row: object) -> None:
        self.added.append(row)
        row_id = getattr(row, "id", None)
        if row_id is not None:
            self.store[(type(row), row_id)] = row

    def flush(self) -> None:
        return None

    def get(self, model: type, key: object, **_k: object) -> object | None:
        return self.store.get((model, key))

    def scalars(self, _stmt: object) -> MagicMock:
        out = MagicMock()
        out.all.return_value = [
            row
            for (model, _), row in self.store.items()
            if model is GitWorkspaceRow
            and getattr(row, "status", None)
            in {
                "active",
                "restricted",
                "snapshot_frozen",
                "conflicted",
            }
        ]
        return out


def test_prepare_authorized_root_binds_grant_directory(tmp_path: Path) -> None:
    root = tmp_path / "user_project"
    root.mkdir()
    session = _Mem()
    project = MagicMock(id="proj_1", directory_grant_id="grant_1")
    baseline = MagicMock(
        id="base_1",
        project_id="proj_1",
        status="ready",
        is_git=False,
        git_commit=None,
    )
    grant = MagicMock(
        id="grant_1",
        status="active",
        normalized_root=str(root),
        directory_identity="id-1",
    )
    from agentforge.storage.models import DirectoryGrantRow, Project, ProjectBaselineRow

    session.store[(Project, "proj_1")] = project
    session.store[(ProjectBaselineRow, "base_1")] = baseline
    session.store[(DirectoryGrantRow, "grant_1")] = grant

    store = MagicMock()
    svc = GitWorkspaceService(session, store, tmp_path / "state")  # type: ignore[arg-type]
    body = PrepareWorktreeRequest.model_validate(
        {
            "projectId": "proj_1",
            "baselineId": "base_1",
            "strategy": "authorized_root",
            "sourceRoot": str(root),
            "directoryIdentity": "id-1",
            "roleId": "role_dev",
        }
    )
    view = svc.prepare_worktree(body, fixed_workspace_id="gwt_test", fixed_worktree_path=root)
    assert view.workspace_id == "gwt_test"
    assert view.strategy == "authorized_root"
    assert Path(view.worktree_path).resolve() == root.resolve()
    assert "authorized_root_live_writes" in view.restrictions


def test_prepare_authorized_root_rejects_concurrent_bind(tmp_path: Path) -> None:
    root = tmp_path / "user_project"
    root.mkdir()
    session = _Mem()
    from agentforge.storage.models import DirectoryGrantRow, Project, ProjectBaselineRow

    project = MagicMock(id="proj_1", directory_grant_id="grant_1")
    baseline = MagicMock(
        id="base_1",
        project_id="proj_1",
        status="ready",
        is_git=False,
        git_commit=None,
    )
    grant = MagicMock(
        id="grant_1",
        status="active",
        normalized_root=str(root),
        directory_identity="id-1",
    )
    session.store[(Project, "proj_1")] = project
    session.store[(ProjectBaselineRow, "base_1")] = baseline
    session.store[(DirectoryGrantRow, "grant_1")] = grant
    rival = GitWorkspaceRow(
        id="gwt_other",
        project_id="proj_1",
        baseline_id="base_1",
        strategy="authorized_root",
        status="active",
        worktree_path=str(root.resolve()),
        source_root=str(root.resolve()),
        head_commit=None,
        dirty_included=True,
        dirty_snapshot_id=None,
        attempt_id=None,
        role_id="role_a",
        restrictions=[],
        message=None,
    )
    session.store[(GitWorkspaceRow, "gwt_other")] = rival

    svc = GitWorkspaceService(session, MagicMock(), tmp_path / "state")  # type: ignore[arg-type]
    body = PrepareWorktreeRequest.model_validate(
        {
            "projectId": "proj_1",
            "baselineId": "base_1",
            "strategy": "authorized_root",
            "sourceRoot": str(root),
            "directoryIdentity": "id-1",
        }
    )
    with pytest.raises(GitWorkspaceError) as exc:
        svc.prepare_worktree(body, fixed_workspace_id="gwt_new", fixed_worktree_path=root)
    assert exc.value.code == "authorized_root_in_use"


def test_force_remove_never_deletes_user_root(tmp_path: Path) -> None:
    root = tmp_path / "user_project"
    root.mkdir()
    marker = root / "keep.txt"
    marker.write_text("safe", encoding="utf-8")
    svc = GitWorkspaceService(_Mem(), MagicMock(), tmp_path / "state")  # type: ignore[arg-type]
    svc._force_remove_worktree(root, root)
    assert marker.exists()
