"""FE-01: Origin allowlist, CORS preflight, and namespaced delivery ops."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agentforge.api.app import create_app
from agentforge.core.config import Settings


def _settings(**kwargs: object) -> Settings:
    base = {
        "api_token": "test-token-" + "x" * 48,
        "internal_signing_key": "k" * 48,
        "allowed_origins": [],
    }
    base.update(kwargs)
    return Settings(**base)  # type: ignore[arg-type]


def test_origin_without_allowlist_rejected() -> None:
    app = create_app(_settings(allowed_origins=[]))
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        response = tc.get("/api/v1/health", headers={"Origin": "http://127.0.0.1:5173"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ORIGIN_REJECTED"


def test_allowlisted_origin_can_read_health() -> None:
    app = create_app(_settings(allowed_origins=["http://127.0.0.1:5173"]))
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        response = tc.get("/api/v1/health", headers={"Origin": "http://127.0.0.1:5173"})
        assert response.status_code == 200
        assert response.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"


def test_cli_without_origin_still_allowed() -> None:
    app = create_app(_settings(allowed_origins=[]))
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        response = tc.get("/api/v1/health")
        assert response.status_code == 200


def test_preflight_requires_allowlist() -> None:
    app = create_app(_settings(allowed_origins=["http://127.0.0.1:5173"]))
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        ok = tc.options(
            "/api/v1/projects",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert ok.status_code == 204
        denied = tc.options(
            "/api/v1/projects",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert denied.status_code == 403


def test_delivery_operation_path_is_namespaced() -> None:
    paths = set(create_app(_settings()).openapi().get("paths", {}))
    assert "/api/v1/delivery/operations/{operation_id}" in paths
    assert "/api/v1/operations/{operation_id}" in paths
    assert "/api/v1/projects" in paths
    assert "/api/v1/runs" in paths
    assert "/api/v1/agent-profiles" in paths
    assert "/api/v1/agent-profiles/{profile_id}" in paths
