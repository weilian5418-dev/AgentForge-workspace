"""Capture environment manifest for capacity experiments (D18-14)."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Any


def capture_environment_manifest(
    *,
    state_dir: Path | None = None,
    api_workers: int | None = None,
    queue_workers: int | None = None,
) -> dict[str, Any]:
    """OS read-only snapshot for this sampling window — not historical memory claims."""
    unknown: list[str] = []
    cpu_count = os.cpu_count()
    mem_total: int | None = None
    mem_available: int | None = None
    # Prefer platform modules; do not pip-install psutil at runtime.
    try:
        import psutil  # type: ignore[import-untyped]

        vm = psutil.virtual_memory()
        mem_total = int(vm.total)
        mem_available = int(vm.available)
    except Exception:
        unknown.append("memory_psutil_unavailable")

    disk = None
    if state_dir is not None:
        try:
            usage = shutil.disk_usage(state_dir if state_dir.exists() else Path.cwd())
            disk = {
                "totalBytes": usage.total,
                "freeBytes": usage.free,
                "freeRatio": (usage.free / usage.total) if usage.total else None,
                "path": str(state_dir),
            }
        except OSError:
            unknown.append("disk_unreadable")

    return {
        "sampledAtWindow": "current",
        "os": platform.system(),
        "osRelease": platform.release(),
        "arch": platform.machine(),
        "pythonVersion": platform.python_version(),
        "cpuLogicalCount": cpu_count,
        "memoryTotalBytes": mem_total,
        "memoryAvailableBytes": mem_available,
        "memoryNote": "RSS vs private working set not equated; shared pages not summed",
        "disk": disk,
        "apiWorkers": api_workers,
        "queueWorkers": queue_workers,
        "containerLimits": "unknown",
        "modelLocal": "unknown",
        "cacheState": "unknown",
        "otherWorkloads": "unknown",
        "coverageGaps": unknown,
        "note": "values are this sample window only; do not reuse historical GiB as current",
    }
