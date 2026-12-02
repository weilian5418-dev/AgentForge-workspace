"""Native folder pick bridge for loopback UI."""

from __future__ import annotations

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agentforge.api.app import create_app
from agentforge.core.config import Settings
from agentforge.local.folder_picker import (
    FolderPickCancelled,
    FolderPickResult,
    FolderPickUnsupported,
)

TOKEN = "a" * 32


def _app() -> object:
    settings = Settings(api_token=SecretStr(TOKEN), database_url="postgresql+psycopg://x/y")
    return create_app(settings)


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_pick_requires_auth() -> None:
    with TestClient(_app(), base_url="http://127.0.0.1") as client:
        assert client.post("/api/v1/local/directory-grants/pick").status_code == 401


def test_pick_rejects_non_loopback() -> None:
    app = _app()
    app.state.folder_picker = lambda: FolderPickResult(root_path=r"D:\Alpha")
    with TestClient(app, base_url="http://example.com") as client:
        res = client.post("/api/v1/local/directory-grants/pick", headers=_auth())
    assert res.status_code == 403


def test_pick_returns_path_when_selected() -> None:
    app = _app()
    app.state.folder_picker = lambda: FolderPickResult(root_path=r"D:\work\my-project")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        res = client.post("/api/v1/local/directory-grants/pick", headers=_auth())
    assert res.status_code == 200
    assert res.json()["rootPath"] == r"D:\work\my-project"


def test_pick_cancelled() -> None:
    def _cancel() -> FolderPickResult:
        raise FolderPickCancelled()

    app = _app()
    app.state.folder_picker = _cancel
    with TestClient(app, base_url="http://127.0.0.1") as client:
        res = client.post("/api/v1/local/directory-grants/pick", headers=_auth())
    assert res.status_code == 409
    assert "folder_pick_cancelled" in res.text


def test_pick_unsupported() -> None:
    def _unsupported() -> FolderPickResult:
        raise FolderPickUnsupported("not windows")

    app = _app()
    app.state.folder_picker = _unsupported
    with TestClient(app, base_url="http://127.0.0.1") as client:
        res = client.post("/api/v1/local/directory-grants/pick", headers=_auth())
    assert res.status_code == 501
    assert "folder_pick_unsupported" in res.text
