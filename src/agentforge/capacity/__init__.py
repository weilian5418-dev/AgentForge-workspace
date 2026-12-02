"""Capacity measurement and resource admission (D18)."""

from agentforge.capacity.admission import evaluate_resource_admission
from agentforge.capacity.environment import capture_environment_manifest
from agentforge.capacity.workloads import plan_capacity_experiment

__all__ = [
    "capture_environment_manifest",
    "evaluate_resource_admission",
    "plan_capacity_experiment",
]
