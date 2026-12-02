from __future__ import annotations

import pytest

from agentforge.planning.service import PlanningError, PlanningService
from agentforge.templates.compiler import TrustedTemplateProposal


class _DummySession:
    pass


def test_propose_from_template_rejects_untrusted_payload() -> None:
    service = PlanningService(_DummySession())  # type: ignore[arg-type]
    with pytest.raises(PlanningError) as exc:
        service.propose_from_template(
            "run_x",
            object(),
            expected_status_version=1,
            expected_plan_version=None,
        )
    assert exc.value.code == "untrusted_template_proposal"


def test_trusted_proposal_type_export() -> None:
    assert TrustedTemplateProposal.__dataclass_fields__  # type: ignore[attr-defined]
