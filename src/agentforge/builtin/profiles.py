"""Builtin executor opt-in profiles and passive capability matrix (D17-01)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from agentforge.adapters.base import AdapterCapabilityMatrix, CapabilitySupport
from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.core.config import Settings

BUILTIN_PRODUCT_ID = "agentforge_builtin"
BUILTIN_ADAPTER_ID = "builtin_agent"
BUILTIN_ADAPTER_VERSION = "0.1.0"
BUILTIN_PRODUCT_KIND = "platform_builtin"

BuiltinEngine = Literal["langchain_bounded_v1"]
BUILTIN_ENGINE_LANGCHAIN: BuiltinEngine = "langchain_bounded_v1"
ExecutionEnvironment = Literal["host_authorized"]


class BuiltinExecutorLimits(ContractModel):
    max_model_calls: int = Field(default=20, ge=1, le=200, strict=True)
    max_tool_steps: int = Field(default=40, ge=1, le=400, strict=True)
    max_concurrent_tools: int = Field(default=1, ge=1, le=1, strict=True)
    max_execution_seconds: int = Field(default=1800, ge=1, le=86_400, strict=True)
    max_wait_seconds: int = Field(default=86_400, ge=1, le=604_800, strict=True)
    max_repeated_failure: int = Field(default=3, ge=1, le=20, strict=True)


class BuiltinDelegationPolicy(ContractModel):
    enabled: bool = Field(default=False, strict=True)
    max_depth: int = Field(default=0, ge=0, le=0, strict=True)
    max_children: int = Field(default=0, ge=0, le=0, strict=True)
    max_concurrent_children: int = Field(default=0, ge=0, le=0, strict=True)


class BuiltinFeatureFlags(ContractModel):
    deep_agents: bool = Field(default=False, strict=True)
    mcp: bool = Field(default=False, strict=True)
    retrieval: bool = Field(default=False, strict=True)


class BuiltinExecutorProfile(ContractModel):
    """Immutable configuration snapshot for one builtin executor registration."""

    profile_id: OpaqueId
    config_version: int = Field(ge=1, strict=True)
    config_hash: Sha256Hex
    engine: BuiltinEngine = BUILTIN_ENGINE_LANGCHAIN
    framework_fingerprint: ShortText
    provider_profile_ref: OpaqueId | None = None
    policy_refs: list[OpaqueId] = Field(default_factory=list, max_length=32)
    toolset_version: ShortText = "builtin-restricted-v1"
    execution_environment: ExecutionEnvironment = "host_authorized"
    limits: BuiltinExecutorLimits = Field(default_factory=BuiltinExecutorLimits)
    context_policy_ref: OpaqueId | None = None
    summary_policy_ref: OpaqueId | None = None
    checkpoint_format_version: int = Field(default=1, ge=1, strict=True)
    features: BuiltinFeatureFlags = Field(default_factory=BuiltinFeatureFlags)
    delegation: BuiltinDelegationPolicy = Field(default_factory=BuiltinDelegationPolicy)
    enabled: bool = Field(default=False, strict=True)

    @field_validator("engine")
    @classmethod
    def engine_first_version(cls, value: str) -> BuiltinEngine:
        if value != BUILTIN_ENGINE_LANGCHAIN:
            raise ValueError("only langchain_bounded_v1 is supported in D17 first release")
        return BUILTIN_ENGINE_LANGCHAIN


def is_builtin_enabled(settings: Settings | None = None) -> bool:
    cfg = settings if settings is not None else Settings()
    return bool(cfg.builtin_executor_enabled)


def is_platform_builtin_product(product_id: str) -> bool:
    return product_id == BUILTIN_PRODUCT_ID


def framework_fingerprint() -> str:
    """Passive installed-package fingerprint — not a capability claim."""
    parts: list[str] = []
    for name in ("langchain", "langchain_core", "langgraph"):
        try:
            mod = __import__(name)
            ver = getattr(mod, "__version__", "unknown")
        except Exception:  # noqa: BLE001 — fingerprint must not raise
            ver = "missing"
        parts.append(f"{name}={ver}")
    return ";".join(parts)


def compute_profile_config_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_builtin_profile(
    profile: BuiltinExecutorProfile,
    *,
    settings: Settings | None = None,
) -> BuiltinExecutorProfile:
    """Passive validation only — never invokes models, tools, or workers."""
    from agentforge.builtin.deepagents_bridge import assert_deep_agents_not_enabled

    assert_deep_agents_not_enabled(profile)
    if profile.features.deep_agents:
        raise ValueError(
            "deepAgents requires a separate audited profile; default engine forbids it"
        )
    if profile.delegation.enabled or profile.delegation.max_depth > 0:
        raise ValueError("delegation is disabled for langchain_bounded_v1 first release")
    if profile.features.mcp:
        raise ValueError("mcp tools require D16 constraints; first release keeps mcp=false")
    if profile.features.retrieval:
        raise ValueError("retrieval requires D14 constraints; first release keeps retrieval=false")
    if profile.limits.max_concurrent_tools != 1:
        raise ValueError("first release requires serial tools (maxConcurrentTools=1)")
    expected = framework_fingerprint()
    if profile.framework_fingerprint != expected:
        # Soft mismatch: caller may re-stamp; refuse only when feature is on and
        # fingerprint claims a verified value that does not match this process.
        if is_builtin_enabled(settings) and profile.enabled:
            raise ValueError(
                "frameworkFingerprint does not match this process; re-register the profile"
            )
    return profile


def build_builtin_capability_matrix(
    *,
    settings: Settings | None = None,
    profile: BuiltinExecutorProfile | None = None,
    tool_calling_evidenced: bool = False,
    runner_write_evidenced: bool = False,
    stop_evidenced: bool = False,
    checkpoint_evidenced: bool = False,
) -> AdapterCapabilityMatrix:
    """Capability matrix from evidence flags — package presence alone is not support."""
    enabled = is_builtin_enabled(settings)
    profile_ok = profile is not None and profile.enabled and enabled

    def _cap(ok: bool, *, need_feature: bool = True) -> CapabilitySupport:
        if need_feature and not enabled:
            return "unsupported"
        if not profile_ok and need_feature:
            return "unsupported"
        return "supported" if ok else "unknown"

    caps: dict[str, CapabilitySupport] = {
        "inspect": "supported",
        "validate": "supported",
        "createSession": _cap(True),
        "submitTask": _cap(True),
        "events": _cap(True),
        "message": _cap(True),
        "approval": _cap(True),
        "requestStop": _cap(stop_evidenced),
        "inspectExecution": _cap(True),
        "resumeOrHandoff": _cap(checkpoint_evidenced),
        "close": _cap(True),
        "workspaceBinding": _cap(True),
        "stopConfirmation": _cap(stop_evidenced),
        "approvalRoundtrip": _cap(True),
        "modelToolCalling": _cap(tool_calling_evidenced),
        "controlledWrite": _cap(runner_write_evidenced),
        "delegation": "unsupported",
        "deepAgents": "unsupported",
    }
    # Scheduling requires evidenced model tools + stop path when feature is on.
    if enabled and profile_ok:
        if not tool_calling_evidenced:
            caps["submitTask"] = "unknown"
            caps["modelToolCalling"] = "unknown"
        if not stop_evidenced:
            caps["requestStop"] = "unknown"
            caps["stopConfirmation"] = "unknown"
        if not runner_write_evidenced:
            caps["controlledWrite"] = "unknown"

    evidence: list[str] = [
        f"feature:{'on' if enabled else 'off'}",
        f"engine:{BUILTIN_ENGINE_LANGCHAIN}",
        f"framework:{framework_fingerprint()}",
        "passive_check_no_model_call",
    ]
    if profile is not None:
        evidence.append(f"profile:{profile.profile_id}")
        evidence.append(f"toolset:{profile.toolset_version}")

    return AdapterCapabilityMatrix(
        product_id=BUILTIN_PRODUCT_ID,
        product_version=BUILTIN_ADAPTER_VERSION,
        adapter_id=BUILTIN_ADAPTER_ID,
        adapter_version=BUILTIN_ADAPTER_VERSION,
        environment="platform",
        checked_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        capabilities=caps,
        limits={
            "productKind": BUILTIN_PRODUCT_KIND,
            "countsTowardExternalT0": False,
            "delegation": "unsupported",
            "deepAgents": "disabled",
            "maxModelCalls": (profile.limits.max_model_calls if profile else 20),
            "maxToolSteps": (profile.limits.max_tool_steps if profile else 40),
            "maxConcurrentTools": 1,
        },
        evidence_refs=evidence,
    )


def default_disabled_profile(*, profile_id: str = "builtin_default") -> BuiltinExecutorProfile:
    fingerprint = framework_fingerprint()
    body = {
        "profileId": profile_id,
        "configVersion": 1,
        "engine": BUILTIN_ENGINE_LANGCHAIN,
        "frameworkFingerprint": fingerprint,
        "toolsetVersion": "builtin-restricted-v1",
        "executionEnvironment": "host_authorized",
        "enabled": False,
        "features": {"deepAgents": False, "mcp": False, "retrieval": False},
        "delegation": {
            "enabled": False,
            "maxDepth": 0,
            "maxChildren": 0,
            "maxConcurrentChildren": 0,
        },
    }
    return BuiltinExecutorProfile.model_validate(
        {
            **body,
            "configHash": compute_profile_config_hash(body),
            "limits": BuiltinExecutorLimits().model_dump(by_alias=True),
            "checkpointFormatVersion": 1,
        }
    )
