"""Compatibility vector capture and evaluation (D19-01)."""

from __future__ import annotations

import platform
import sys
from typing import Any

from agentforge.contracts.operations import (
    CompatibilityReport,
    CompatibilityVector,
    ReleaseManifest,
)
from agentforge.core.config import Settings


def capture_version_vector(
    settings: Settings | None = None,
    *,
    package_version: str = "0.1.0",
    deployment_epoch: int = 1,
) -> CompatibilityVector:
    settings = settings or Settings()
    return CompatibilityVector(
        package_version=package_version,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        platform=f"{platform.system()}-{platform.machine()}",
        app_alembic_revision=settings.expected_alembic_revision,
        queue_schema_version=None,  # unknown until probed
        graph_checkpointer_version=None,
        serde_version="1",
        deployment_epoch=deployment_epoch,
    )


def evaluate_compatibility(
    *,
    required: CompatibilityVector | ReleaseManifest,
    actual: CompatibilityVector,
) -> CompatibilityReport:
    vector = required.compatibility if isinstance(required, ReleaseManifest) else required
    reasons: list[str] = []
    decision: str = "compatible"

    if actual.app_alembic_revision != vector.app_alembic_revision:
        reasons.append(f"app_alembic:{actual.app_alembic_revision}!={vector.app_alembic_revision}")
        decision = "blocked"

    # Python major.minor must match project constraint surface
    if (
        not actual.python_version.startswith(".".join(vector.python_version.split(".")[:2]))
        and vector.python_version.split(".")[:2] != actual.python_version.split(".")[:2]
    ):
        # Allow patch skew within same minor when required uses full version
        req_mm = ".".join(vector.python_version.split(".")[:2])
        act_mm = ".".join(actual.python_version.split(".")[:2])
        if req_mm != act_mm:
            reasons.append(f"python:{actual.python_version}!={vector.python_version}")
            decision = "blocked"

    if vector.queue_schema_version and actual.queue_schema_version is None:
        reasons.append("queue_schema:unmeasured")
        decision = "unknown" if decision == "compatible" else decision
    elif (
        vector.queue_schema_version
        and actual.queue_schema_version
        and vector.queue_schema_version != actual.queue_schema_version
    ):
        reasons.append("queue_schema_mismatch")
        decision = "blocked"

    if vector.graph_checkpointer_version and actual.graph_checkpointer_version is None:
        reasons.append("graph_checkpointer:unmeasured")
        if decision == "compatible":
            decision = "unknown"

    if vector.deployment_epoch > actual.deployment_epoch:
        reasons.append("deployment_epoch_behind")
        decision = "blocked"

    return CompatibilityReport(
        decision=decision,  # type: ignore[arg-type]
        reasons=reasons,
        vector=actual,
        installed_equals_usable=False,
        detail=(
            "package present does not imply product usable; "
            "unsupported/unknown dimensions stay explicit"
            if decision != "compatible"
            else "vector fields that match do not auto-claim full product readiness"
        ),
    )


def compatibility_as_dict(report: CompatibilityReport) -> dict[str, Any]:
    return report.model_dump(mode="json", by_alias=True)
