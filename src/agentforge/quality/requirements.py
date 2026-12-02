"""FR/BE/OPS/F requirement baseline and minimum evidence levels (D20-01)."""

from __future__ import annotations

from agentforge.contracts.quality import EvidenceLevel, RequirementSpec

# Titles kept short; full acceptance criteria live in the D20 plan §6/§8.
_FR_TITLES: dict[str, tuple[str, EvidenceLevel]] = {
    "FR-01": ("startup_diagnostics", "isolated_install_restore"),
    "FR-02": ("project_input_preflight", "real_files_git"),
    "FR-03": ("suggested_modes", "unit_mechanism"),
    "FR-04": ("plan_contract", "real_database"),
    "FR-05": ("concurrent_dependencies", "real_database"),
    "FR-06": ("real_dual_product", "real_product"),
    "FR-07": ("fixed_publish", "real_files_git"),
    "FR-08": ("integration_delivery", "real_files_git"),
    "FR-09": ("markdown_delivery", "real_files_git"),
    "FR-10": ("pptx_delivery", "real_files_git"),
    "FR-11": ("directed_rework", "real_product"),
    "FR-12": ("control_recovery", "real_product"),
    "FR-13": ("auth_budget", "real_database"),
    "FR-14": ("planning_model", "real_target_service"),
    "FR-15": ("templates", "real_files_git"),
    "FR-16": ("state_events", "real_database"),
    "FR-17": ("final_acceptance", "real_database"),
    "FR-18": ("mcp_tools", "real_target_service"),
    "FR-19": ("eval_tracking", "real_capacity"),
    "FR-20": ("local_security", "unit_mechanism"),
    "FR-21": ("local_discovery", "real_product"),
    "FR-22": ("access_levels", "real_product"),
    "FR-23": ("instance_assignment", "real_product"),
    "FR-24": ("structured_messaging", "real_product"),
    "FR-25": ("stage_gates", "real_database"),
    "FR-26": ("native_approvals", "real_product"),
    "FR-27": ("auto_advance", "real_product"),
}

_F_TITLES: dict[str, str] = {f"F-{i:02d}": f"fault_matrix_{i:02d}" for i in range(1, 21)}

# Optional only when explicitly disabled in scope — never substitutes FR-06 products.
OPTIONAL_BE13 = RequirementSpec(
    requirement_id="BE-13",
    kind="BE",
    title="optional_builtin_executor",
    required=False,
    optional_when_disabled=True,
    min_evidence_level="real_product",
    notes="N/A only when scope disables builtin; never counts as external product",
)

ALWAYS_REQUIRED_IDS = frozenset(
    {f"FR-{i:02d}" for i in range(1, 28)} | {f"F-{i:02d}" for i in range(1, 21)}
)


def build_requirement_catalog() -> list[RequirementSpec]:
    rows: list[RequirementSpec] = []
    for rid, (title, level) in _FR_TITLES.items():
        rows.append(
            RequirementSpec(
                requirement_id=rid,
                kind="FR",
                title=title,
                required=True,
                optional_when_disabled=False,
                min_evidence_level=level,
            )
        )
    for rid, title in _F_TITLES.items():
        rows.append(
            RequirementSpec(
                requirement_id=rid,
                kind="F",
                title=title,
                required=True,
                optional_when_disabled=False,
                min_evidence_level="unit_mechanism",
                notes="fault matrix — escalate evidence level per scenario",
            )
        )
    rows.append(OPTIONAL_BE13)
    rows.append(
        RequirementSpec(
            requirement_id="OPS-01",
            kind="OPS",
            title="install_upgrade_restore",
            required=True,
            min_evidence_level="isolated_install_restore",
        )
    )
    rows.append(
        RequirementSpec(
            requirement_id="R-21",
            kind="R",
            title="cross_product_release_gate",
            required=True,
            min_evidence_level="real_product",
        )
    )
    return rows


def requirement_by_id() -> dict[str, RequirementSpec]:
    return {r.requirement_id: r for r in build_requirement_catalog()}
