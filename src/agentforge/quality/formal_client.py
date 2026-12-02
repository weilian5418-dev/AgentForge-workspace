"""Formal business-entry client for QA campaigns (D20-07)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

DomainCreateRun = Callable[..., str]


class FormalClientError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FormalClient:
    """Thin wrapper — never forges terminal Run status without a real hook."""

    def __init__(self, create_run: DomainCreateRun | None = None) -> None:
        self._create_run = create_run

    @property
    def has_create_run_hook(self) -> bool:
        return self._create_run is not None

    def create_run(self, **kwargs: Any) -> str:
        if self._create_run is None:
            raise FormalClientError(
                "create_run_hook_absent",
                "no formal create_run hook — refusing to forge a pending demo Run",
            )
        return self._create_run(**kwargs)
