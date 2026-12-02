"""Local directory-grant bridge: confirmation gates without opening anonymous paths."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agentforge.api.app import create_app
from agentforge.contracts.grants import DirectoryGrant
from agentforge.core.config import Settings

TOKEN = "a" * 32


def _client() -> TestClient:
    settings = Settings(api_token=SecretStr(TOKEN), database_url="postgresql+psycopg://x/y")
    app = create_app(settings)
    app.state.database = MagicMock()
    return TestClient(app, base_url="http://127.0.0.1")


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_bridge_status_requires_auth() -> None:
    with _client() as client:
        assert client.get("/api/v1/local/directory-grants/bridge").status_code == 401


def test_bridge_status_ok_when_authed() -> None:
    with _client() as client:
        res = client.get("/api/v1/local/directory-grants/bridge", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["available"] is True
    assert body["loopbackOnly"] is True
    assert body["requiresExplicitConfirm"] is True


def test_create_rejects_confirm_mismatch() -> None:
    with _client() as client:
        res = client.post(
            "/api/v1/local/directory-grants",
            headers=_auth(),
            json={
                "rootPath": "D:\\Alpha",
                "confirmRootPath": "D:\\Beta",
                "iAuthorizeThisDirectory": True,
            },
        )
    assert res.status_code == 422
    assert "confirm_mismatch" in res.text


def test_create_rejects_missing_ack() -> None:
    with _client() as client:
        res = client.post(
            "/api/v1/local/directory-grants",
            headers=_auth(),
            json={
                "rootPath": "D:\\Alpha",
                "confirmRootPath": "D:\\Alpha",
                "iAuthorizeThisDirectory": False,
            },
        )
    assert res.status_code == 422
    assert "confirmation_required" in res.text


def test_create_success_calls_same_grant_path() -> None:
    now = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
    grant = DirectoryGrant.model_validate(
        {
            "grantId": "grant_test123",
            "authorizedUser": "legion",
            "environmentId": "env_1",
            "normalizedRoot": "D:\\Alpha",
            "directoryIdentity": "a" * 64,
            "allowedOperations": ["read_metadata", "read_content", "baseline_inspect"],
            "grantVersion": 1,
            "status": "active",
            "createdAt": now,
            "revokedAt": None,
        }
    )
    with _client() as client:
        with (
            patch("agentforge.api.local_grants.unit_of_work_connection") as uow_ctx,
            patch(
                "agentforge.api.local_grants.create_directory_grant", return_value=grant
            ) as create_fn,
        ):
            uow = MagicMock()
            uow_ctx.return_value.__enter__.return_value = uow
            uow_ctx.return_value.__exit__.return_value = None
            res = client.post(
                "/api/v1/local/directory-grants",
                headers=_auth(),
                json={
                    "rootPath": "D:\\Alpha",
                    "confirmRootPath": "D:\\Alpha",
                    "iAuthorizeThisDirectory": True,
                },
            )
    assert res.status_code == 200
    assert res.json()["grantId"] == "grant_test123"
    create_fn.assert_called_once()
