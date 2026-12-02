"""Loopback UI handoff: anonymous claim of local API token."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agentforge.api.app import create_app
from agentforge.api.ui_handoff import _ClaimRateLimiter
from agentforge.core.config import Settings
from agentforge.core.credentials import CredentialError

TOKEN = "a" * 32


def _client(**settings_kwargs: object) -> TestClient:
    settings = Settings(api_token=SecretStr(TOKEN), **settings_kwargs)  # type: ignore[arg-type]
    app = create_app(settings)
    return TestClient(app, base_url="http://127.0.0.1")


def test_bridge_status_anonymous_on_loopback() -> None:
    with _client() as client:
        res = client.get("/api/v1/local/ui-handoff/bridge")
    assert res.status_code == 200
    body = res.json()
    assert body["available"] is True
    assert body["loopbackOnly"] is True


def test_claim_returns_token_without_bearer() -> None:
    with _client() as client:
        res = client.post("/api/v1/local/ui-handoff/claim")
    assert res.status_code == 200
    body = res.json()
    assert body["apiToken"] == TOKEN
    assert body["credentialSource"] == "environment"


def test_claim_rejects_non_loopback_host() -> None:
    settings = Settings(api_token=SecretStr(TOKEN))
    app = create_app(settings)
    with TestClient(app, base_url="http://example.com") as client:
        res = client.post("/api/v1/local/ui-handoff/claim")
    assert res.status_code == 403


def test_claim_unavailable_without_credentials() -> None:
    settings = Settings(api_token=SecretStr(TOKEN))
    app = create_app(settings)
    with (
        patch("agentforge.api.ui_handoff.read_token", side_effect=CredentialError("missing")),
        TestClient(app, base_url="http://127.0.0.1") as client,
    ):
        res = client.post("/api/v1/local/ui-handoff/claim")
    assert res.status_code == 503


def test_claim_rate_limited() -> None:
    limiter = _ClaimRateLimiter(limit=2, window_sec=60.0)
    assert limiter.allow("127.0.0.1")
    assert limiter.allow("127.0.0.1")
    assert not limiter.allow("127.0.0.1")

    settings = Settings(api_token=SecretStr(TOKEN))
    app = create_app(settings)
    app.state.ui_handoff_limiter = _ClaimRateLimiter(limit=2, window_sec=60.0)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/api/v1/local/ui-handoff/claim").status_code == 200
        assert client.post("/api/v1/local/ui-handoff/claim").status_code == 200
        third = client.post("/api/v1/local/ui-handoff/claim")
    assert third.status_code == 429
