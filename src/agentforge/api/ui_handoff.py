"""Loopback-only UI handoff: claim local API token without pasting (same-user privilege)."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from agentforge.api.loopback_guard import assert_loopback
from agentforge.contracts.system import UiHandoffBridgeStatus, UiHandoffClaimResponse
from agentforge.core.config import Settings
from agentforge.core.credentials import CredentialError, read_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/local/ui-handoff", tags=["ui-handoff"])

_CLAIM_LIMIT = 5
_CLAIM_WINDOW_SEC = 60.0


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


class _ClaimRateLimiter:
    """Process-local sliding window by client key (never logs secrets)."""

    def __init__(self, limit: int = _CLAIM_LIMIT, window_sec: float = _CLAIM_WINDOW_SEC) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = now if now is not None else time.monotonic()
        bucket = self._hits[key]
        cutoff = ts - self.window_sec
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(ts)
        return True


def _rate_limiter(request: Request) -> _ClaimRateLimiter:
    limiter = getattr(request.app.state, "ui_handoff_limiter", None)
    if limiter is None:
        limiter = _ClaimRateLimiter()
        request.app.state.ui_handoff_limiter = limiter
    return cast(_ClaimRateLimiter, limiter)


def _client_key(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@router.get("/bridge", response_model=UiHandoffBridgeStatus)
def bridge_status(request: Request) -> UiHandoffBridgeStatus:
    assert_loopback(request, bridge="ui_handoff")
    return UiHandoffBridgeStatus.model_validate(
        {
            "available": True,
            "loopbackOnly": True,
            "note": "Loopback claim returns the local API token; same privilege as reading the credential file.",
        }
    )


@router.post("/claim", response_model=UiHandoffClaimResponse)
def claim_ui_handoff(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    limiter: Annotated[_ClaimRateLimiter, Depends(_rate_limiter)],
) -> UiHandoffClaimResponse:
    assert_loopback(request, bridge="ui_handoff")
    key = _client_key(request)
    if not limiter.allow(key):
        logger.info("ui_handoff_claim_rate_limited client=%s", key)
        raise HTTPException(
            429, "ui_handoff_rate_limited: Too many claim attempts; try again shortly"
        )
    try:
        token = read_token(settings)
    except CredentialError:
        logger.info("ui_handoff_claim_no_credentials client=%s", key)
        raise HTTPException(
            503,
            "credentials_unavailable: Run agentforge init to create local credentials first",
        ) from None
    logger.info("ui_handoff_claim_ok client=%s", key)
    source = "environment" if settings.api_token is not None else "local-file"
    return UiHandoffClaimResponse.model_validate({"apiToken": token, "credentialSource": source})
