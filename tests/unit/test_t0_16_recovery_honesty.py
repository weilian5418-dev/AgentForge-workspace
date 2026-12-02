"""T0-16: platform recovery exists; product resumeOrHandoff stays unsupported."""

from __future__ import annotations

from agentforge.adapters.claude_code_agent import ClaudeCodeAgentAdapter
from agentforge.adapters.deepseek_harness_agent import DeepseekHarnessAgentAdapter
from agentforge.recovery.normalize import normalize_resume_result


def test_t0_products_resume_or_handoff_unsupported() -> None:
    claude = ClaudeCodeAgentAdapter().resume_or_handoff(session_ref="s", context={})
    dsh = DeepseekHarnessAgentAdapter().resume_or_handoff(session_ref="s", context={})
    assert claude["status"] == "unsupported"
    assert dsh["status"] == "unsupported"


def test_platform_normalize_maps_unsupported_resume() -> None:
    result = normalize_resume_result(
        {"status": "unsupported", "detail": "resumeOrHandoff not claimed"},
        expected_session_ref="ns_1",
        expected_native_session_id="native_1",
    )
    assert result.kind == "unsupported"


def test_capability_matrix_does_not_fake_resume() -> None:
    for adapter in (ClaudeCodeAgentAdapter(), DeepseekHarnessAgentAdapter()):
        matrix = adapter.validate_capabilities("pending")
        assert matrix.capabilities["resumeOrHandoff"] == "unsupported"
        assert matrix.capabilities["approvalRoundtrip"] == "unsupported"
