"""Platform builtin agent adapter (D17 / BE-13).

Opt-in only. discover/inspect never start workers or call models.
Session/task methods require feature on + injected control bridge.
"""

from __future__ import annotations

from typing import Any

from agentforge.adapters.base import AdapterCapabilityMatrix
from agentforge.adapters.results import failed, outcome, unsupported
from agentforge.builtin.control_bridge import BuiltinControlBridge
from agentforge.builtin.profiles import (
    BUILTIN_ADAPTER_ID,
    BUILTIN_ADAPTER_VERSION,
    BUILTIN_PRODUCT_ID,
    BUILTIN_PRODUCT_KIND,
    build_builtin_capability_matrix,
    default_disabled_profile,
    is_builtin_enabled,
    validate_builtin_profile,
)
from agentforge.core.config import Settings


class BuiltinAgentAdapter:
    adapter_id = BUILTIN_ADAPTER_ID
    adapter_version = BUILTIN_ADAPTER_VERSION
    product_id = BUILTIN_PRODUCT_ID
    product_kind = BUILTIN_PRODUCT_KIND

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        control: BuiltinControlBridge | None = None,
    ) -> None:
        self._settings = settings
        self._control = control

    def _cfg(self) -> Settings:
        return self._settings if self._settings is not None else Settings()

    def bind_control(self, control: BuiltinControlBridge) -> BuiltinAgentAdapter:
        self._control = control
        return self

    def discover(self, environment: str) -> list[dict[str, Any]]:
        return [
            {
                "productId": BUILTIN_PRODUCT_ID,
                "productVersion": BUILTIN_ADAPTER_VERSION,
                "environmentId": environment or "platform",
                "locationRef": "platform:builtin",
                "authStatus": "unknown",
                "productKind": BUILTIN_PRODUCT_KIND,
                "notes": [
                    "platform_builtin",
                    "counts_toward_external_t0:false",
                    f"feature:{'on' if is_builtin_enabled(self._cfg()) else 'off'}",
                    "no_session_started",
                    "no_model_call",
                ],
            }
        ]

    def inspect(self, installation_ref: str) -> dict[str, Any]:
        if installation_ref not in {"platform:builtin", BUILTIN_PRODUCT_ID, self.adapter_id}:
            return failed("unknown builtin installation ref")
        enabled = is_builtin_enabled(self._cfg())
        return outcome(
            "supported",
            detail="platform_builtin_inspect",
            installationRef=installation_ref,
            productKind=BUILTIN_PRODUCT_KIND,
            featureEnabled=enabled,
            schedulable=False if not enabled else None,
            loggedIn=None,
        )

    def validate_capabilities(self, profile_id: str) -> AdapterCapabilityMatrix:
        profile = default_disabled_profile(profile_id=profile_id or "builtin_default")
        try:
            validate_builtin_profile(profile, settings=self._cfg())
        except ValueError:
            pass
        return build_builtin_capability_matrix(settings=self._cfg(), profile=profile)

    def _require_control(self) -> BuiltinControlBridge | dict[str, Any]:
        if not is_builtin_enabled(self._cfg()):
            return unsupported("builtin_executor_enabled=false")
        if self._control is None:
            return failed("builtin control bridge not configured")
        return self._control

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.create_session(
            profile_id=profile_id,
            workspace_id=workspace_id,
            operation_id=operation_id,
            context=context,
        )

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.submit_task(session_ref=session_ref, payload=payload)

    def poll_events(self, *, session_ref: str, cursor: str | None = None) -> list[dict[str, Any]]:
        if not is_builtin_enabled(self._cfg()) or self._control is None:
            return []
        return self._control.poll_events(session_ref=session_ref, cursor=cursor)

    def deliver_message(self, *, session_ref: str, message: dict[str, Any]) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.deliver_message(session_ref=session_ref, message=message)

    def respond_approval(
        self,
        *,
        session_ref: str,
        native_request_id: str,
        decision: str,
        semantic: str | None = None,
        mapped_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _ = mapped_options
        control = self._require_control()
        if isinstance(control, dict):
            return control
        # Builtin approvals are platform decisions — not native product acks.
        return control.respond_approval(
            session_ref=session_ref,
            request_id=native_request_id,
            decision=decision,
            semantic=semantic,
        )

    def request_stop(self, *, session_ref: str, operation_id: str) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.request_stop(session_ref=session_ref, operation_id=operation_id)

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.inspect_execution(session_ref=session_ref)

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.resume_or_handoff(session_ref=session_ref, context=context)

    def close_session(self, *, session_ref: str) -> dict[str, Any]:
        control = self._require_control()
        if isinstance(control, dict):
            return control
        return control.close_session(session_ref=session_ref)
