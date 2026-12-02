"""Release-readiness status surface aligned with D20 acceptance report honesty."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.core.config import Settings
from agentforge.quality.scope import freeze_release_scope
from agentforge.storage.database import check_database, create_database_engine

ACCEPTANCE_REPORT_REF = "docs/acceptance/D20_发布准入报告_2026-11-15.md"

# Observed environment lag documented in the acceptance report (not live probes of
# every named DB). Live probe uses AGENTFORGE_DATABASE_URL when configured.
DOCUMENTED_ENV_LAG = {
    "businessDbName": "agentforge",
    "businessDbObservedRevision": "20261111_0009",
    "isolatedDbName": "agentforge_t0",
    "isolatedDbObservedRevision": "20261115_0030",
    "isolatedDbNote": "E2 2026-11-15: backed up then alembic upgrade head on agentforge_t0 only",
    "businessDbNote": "untouched — still lags source; do not migrate without separate authorization",
    "note": (
        "documented observations — upgrade requires backup/authorization/maintenance; "
        "do not stamp or change version numbers alone"
    ),
}

OPEN_GAPS = (
    "real_dual_product_t0_native_review_recovery",
    "authorized_fault_matrix_f01_f20_qf",
    "isolated_empty_target_restore_rpo_rto",
    "measured_capacity_goalset",
    "business_db_migrate_unauthorized",
)


def build_release_admission_status(
    settings: Settings | None = None,
    *,
    probe_database: bool = True,
) -> dict[str, Any]:
    """Engineering status only — never claims release passed or publishes."""
    settings = settings or Settings()
    scope = freeze_release_scope()
    expected = settings.expected_alembic_revision
    db_probe: dict[str, Any] = {
        "probed": False,
        "status": "unconfigured",
        "message": "AGENTFORGE_DATABASE_URL not set",
        "matchesExpectedHead": False,
    }
    if probe_database and settings.database_url is not None:
        engine = create_database_engine(settings)
        try:
            result = check_database(engine, expected_revision=expected)
        finally:
            if engine is not None:
                engine.dispose()
        db_probe = {
            "probed": True,
            "status": result.status,
            "message": result.message,
            "matchesExpectedHead": result.status == "available",
        }

    env_caught_up = bool(db_probe.get("matchesExpectedHead"))
    return {
        "schemaVersion": SCHEMA_VERSION,
        "expectedAlembicRevision": expected,
        "acceptanceReport": ACCEPTANCE_REPORT_REF,
        "engineeringImplemented": True,
        "unitTestsExist": True,
        "releaseAdmissionPassed": False,
        "releaseEligible": False,
        "published": False,
        "decision": "needs_verification",
        "scopeId": scope.scope_id,
        "scopeHash": scope.scope_hash,
        "database": db_probe,
        "documentedEnvironmentLag": DOCUMENTED_ENV_LAG,
        "environmentCaughtUpWithSource": env_caught_up,
        "openGaps": list(OPEN_GAPS),
        "nextSteps": [
            "freeze_candidate",
            "full_audit_repair",
            "isolated_deploy_joint_debug",
            "complete_t0_and_fault_acceptance",
            "user_release_decision",
        ],
        "note": (
            "D19/D20 have implementation and unit tests; that is not full capability "
            "availability or release admission. API liveness is not full-stack readiness."
        ),
    }
