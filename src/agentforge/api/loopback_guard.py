"""Shared loopback Host/client checks for local-only browser bridges."""

from __future__ import annotations

from fastapi import Request
from starlette.exceptions import HTTPException

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_CLIENTS = frozenset({None, "127.0.0.1", "::1", "testclient", "localhost"})


def assert_loopback(request: Request, *, bridge: str = "local_bridge") -> None:
    host = request.url.hostname
    if host not in _LOOPBACK_HOSTS:
        raise HTTPException(403, f"{bridge}_loopback_only: Host is not loopback")
    client = request.client.host if request.client else None
    if client not in _LOOPBACK_CLIENTS:
        raise HTTPException(403, f"{bridge}_loopback_only: Client is not loopback")
