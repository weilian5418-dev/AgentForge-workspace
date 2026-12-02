"""Regression for review fixups: list cursors and knowledge input versions."""

from __future__ import annotations

from unittest.mock import MagicMock

from sqlalchemy.sql.elements import ColumnElement

from agentforge.projects.inputs import next_input_version


def test_next_input_version_includes_orphaned_rows() -> None:
    session = MagicMock()
    session.scalar.return_value = 1
    assert next_input_version(session, "proj_1", "notes.md") == 2
    stmt = session.scalar.call_args.args[0]
    # Flatten where criteria and ensure we do not filter status == available.
    wheres: list[ColumnElement[bool]] = list(stmt._where_criteria)  # noqa: SLF001
    rendered = " ".join(str(clause) for clause in wheres)
    assert "original_name" in rendered or "original_name" in str(stmt)
    assert "status" not in rendered


def test_list_projects_cursor_uses_last_returned_item() -> None:
    from agentforge.projects.service import ProjectService

    older = MagicMock(id="p_old", updated_at=1, current_baseline_id=None)
    newer = MagicMock(id="p_new", updated_at=2, current_baseline_id=None)
    peek = MagicMock(id="p_peek", updated_at=0, current_baseline_id=None)

    session = MagicMock()
    session.scalars.return_value.all.return_value = [newer, older, peek]
    service = ProjectService(session, settings=MagicMock())
    page, _baselines, next_cursor = service.list_projects(limit=2)
    assert [p.id for p in page] == ["p_new", "p_old"]
    assert next_cursor == "p_old"


def test_preview_store_uses_artifact_store_dirname(tmp_path) -> None:
    from pathlib import Path

    from agentforge.api import preview as preview_api
    from agentforge.core.config import Settings

    settings = Settings(_env_file=None, state_dir=tmp_path)
    store = preview_api._store(settings)  # noqa: SLF001
    assert Path(store.root) == tmp_path / "artifact_store"
