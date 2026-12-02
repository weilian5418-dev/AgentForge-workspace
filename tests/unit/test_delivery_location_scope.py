"""A newly planned run must not inherit another run's delivery worktrees."""

from types import SimpleNamespace
from typing import Any

from agentforge.delivery.acceptance import resolve_artifact_locations
from agentforge.storage.models import GitWorkspaceRow, Project, Run


class LocationSession:
    def __init__(self, workspace_ids: list[str]) -> None:
        self.workspace_ids = workspace_ids

    def get(self, model: Any, key: Any) -> Any:
        if model is Run:
            return SimpleNamespace(project_id="project", baseline_id="shared-baseline")
        if model is Project:
            return SimpleNamespace(root_path="D:/project", workspace_root=None)
        return None

    def scalars(self, query: Any) -> Any:
        if query.column_descriptions[0]["entity"] is GitWorkspaceRow:
            rows = [
                SimpleNamespace(
                    id="worktree-from-other-run",
                    baseline_id="shared-baseline",
                    worktree_path="D:/worktrees/other-run",
                )
            ]
        else:
            rows = self.workspace_ids
        return SimpleNamespace(all=lambda: rows)


def test_planned_run_does_not_show_shared_project_worktrees() -> None:
    locations = resolve_artifact_locations(
        LocationSession([]),  # type: ignore[arg-type]
        run_id="new-run",
        delivery=SimpleNamespace(current_version_id=None),  # type: ignore[arg-type]
    )
    assert [(item.kind, item.path) for item in locations] == [("project_root", "D:/project")]
