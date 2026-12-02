"""Optional Deep Agents engine bridge — default disabled (D17-17).

First release does not load create_deep_agent. Empty tools=/subagents=[] is not
proof that default filesystem/task/execute/summary paths are constrained.
"""

from __future__ import annotations

from typing import Any

from agentforge.builtin.profiles import BuiltinExecutorProfile

DEEP_AGENTS_ENGINE = "deepagents_v1"
DEEP_AGENTS_ENABLED_DEFAULT = False


class DeepAgentsAdmissionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def deep_agents_support_matrix() -> dict[str, Any]:
    return {
        "engine": DEEP_AGENTS_ENGINE,
        "enabled": False,
        "status": "disabled",
        "capabilities": {
            "createDeepAgent": "unsupported",
            "filesystemMiddleware": "unsupported",
            "taskSubagent": "unsupported",
            "executeTool": "unsupported",
            "skillsAutoload": "unsupported",
            "summaryModel": "unsupported",
            "directBackendBypass": "unsupported",
        },
        "detail": (
            "Deep Agents is not admitted in D17 first release. "
            "Package presence or subagents=[] does not count as a security audit."
        ),
        "admissionRequired": [
            "explicit GatewayChatModel for all model paths",
            "all backend read/list/write/edit/execute via Broker",
            "enumerated public toolset equals approved snapshot",
            "no HOME/.claude or repo skills auto-scan as trusted policy",
            "framework-added model/tool/summary calls on budget ledger",
        ],
    }


def audit_generated_deepagent(_graph_or_agent: Any) -> dict[str, Any]:
    """Refuse to treat an unaudited deep agent graph as platform-safe."""
    raise DeepAgentsAdmissionError(
        "DEEP_AGENTS_DISABLED",
        "audit_generated_deepagent is unavailable while deepAgents remains disabled",
    )


def build_broker_backend(*_args: Any, **_kwargs: Any) -> None:
    raise DeepAgentsAdmissionError(
        "DEEP_AGENTS_DISABLED",
        "build_broker_backend requires a completed Deep Agents admission profile",
    )


def verify_all_model_paths(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    raise DeepAgentsAdmissionError(
        "DEEP_AGENTS_DISABLED",
        "verify_all_model_paths requires deepAgents admission",
    )


def assert_deep_agents_not_enabled(profile: BuiltinExecutorProfile | None = None) -> None:
    if profile is not None and profile.features.deep_agents:
        raise DeepAgentsAdmissionError(
            "DEEP_AGENTS_NOT_ADMITTED",
            "profile.features.deepAgents=true is rejected until §15 audit completes",
        )
    if DEEP_AGENTS_ENABLED_DEFAULT:
        raise DeepAgentsAdmissionError(
            "DEEP_AGENTS_DEFAULT_ON",
            "deep agents default must remain false in this release",
        )


def try_import_create_deep_agent() -> dict[str, Any]:
    """Passive import probe — never constructs or runs an agent."""
    try:
        import deepagents

        ver = getattr(deepagents, "__version__", "unknown")
        return {
            "packagePresent": True,
            "version": ver,
            "usable": False,
            "detail": "package may be installed; engine still disabled without admission",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "packagePresent": False,
            "version": None,
            "usable": False,
            "detail": f"import_unavailable:{type(exc).__name__}",
        }
