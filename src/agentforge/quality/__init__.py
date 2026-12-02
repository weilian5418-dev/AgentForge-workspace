"""QA release scope, evidence, and pure gate (D20)."""

from agentforge.quality.gate import evaluate_release_gate
from agentforge.quality.reports import evaluate_campaign, render_acceptance_summary
from agentforge.quality.scenarios.t0 import run_dual_product_task, verify_t0_chain
from agentforge.quality.scope import freeze_release_scope, load_requirement_baseline
from agentforge.quality.status import build_release_admission_status

__all__ = [
    "build_release_admission_status",
    "evaluate_campaign",
    "evaluate_release_gate",
    "freeze_release_scope",
    "load_requirement_baseline",
    "render_acceptance_summary",
    "run_dual_product_task",
    "verify_t0_chain",
]
