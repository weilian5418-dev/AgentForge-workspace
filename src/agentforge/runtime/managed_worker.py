"""Owned queue/control worker runtime with identity-bound cooperative shutdown."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from agentforge.core.config import Settings
from agentforge.runtime.instance import current_process_key

WORKER_COMPONENTS = frozenset({"queue-worker", "graph-driver"})


def registration_path(settings: Settings, component_id: str, registration_id: str) -> Path:
    if component_id not in WORKER_COMPONENTS or not re.fullmatch(r"[a-f0-9]{32}", registration_id):
        raise ValueError("Invalid owned worker registration")
    return settings.runtime_dir / "components" / component_id / f"{registration_id}.json"


def write_registration(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record["heartbeatAt"] = datetime.now(UTC).isoformat()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def stop_requested(path: Path, record: dict[str, Any]) -> bool:
    request = path.with_suffix(".stop.json")
    if not request.is_file():
        return False
    try:
        body = json.loads(request.read_text(encoding="utf-8"))
        return bool(
            body.get("registrationId") == record["registrationId"]
            and body.get("processKey") == record["processKey"]
        )
    except (ValueError, OSError):
        return False


async def run_managed_worker(settings: Settings, component_id: str, registration_id: str) -> None:
    from procrastinate.worker import Worker

    from agentforge.queue.app import build_queue_app
    from agentforge.queue.constants import CONTROL_QUEUE_NAME, DEFAULT_QUEUE_NAME, DRIVER_QUEUE_NAME

    path = registration_path(settings, component_id, registration_id)
    record = {
        "id": component_id,
        "registrationId": registration_id,
        "pid": os.getpid(),
        "processKey": current_process_key(),
        "state": "starting",
        "workerId": None,
    }
    write_registration(path, record)
    engine = None
    try:
        if component_id == "graph-driver":
            from agentforge.queue.control_identity import require_control_role
            from agentforge.storage.database import check_database, create_database_engine

            engine = create_database_engine(settings)
            if engine is None:
                raise RuntimeError("Control database is not configured")
            require_control_role(engine)
            if (
                check_database(engine, expected_revision=settings.expected_alembic_revision).status
                != "available"
            ):
                raise RuntimeError("Control database migrations are not ready")
        app = build_queue_app(settings, async_worker=True)
        async with app.open_async():
            cast(Any, app).perform_import_paths()
            worker: Any = Worker(
                app=app,
                queues=[CONTROL_QUEUE_NAME, DRIVER_QUEUE_NAME]
                if component_id == "graph-driver"
                else [DEFAULT_QUEUE_NAME],
                install_signal_handlers=False,
                shutdown_graceful_timeout=30,
            )
            task = asyncio.create_task(worker.run())
            maintenance_stop = asyncio.Event()

            async def maintenance() -> None:
                if component_id != "graph-driver":
                    await maintenance_stop.wait()
                    return
                from agentforge.driver.sweep import sweep_once
                from agentforge.queue.dispatcher import dispatch_once
                from agentforge.runtime.control import admits_new_work, read_admission

                assert engine is not None
                while not maintenance_stop.is_set():
                    if stop_requested(path, record):
                        return
                    if admits_new_work(read_admission(settings)):
                        await asyncio.to_thread(sweep_once, engine, limit=50)
                    # Existing control messages still need dispatch while draining.
                    await asyncio.to_thread(dispatch_once, settings, limit=50)
                    try:
                        await asyncio.wait_for(maintenance_stop.wait(), timeout=2)
                    except TimeoutError:
                        pass

            maint = asyncio.create_task(maintenance())
            stopping = False
            try:
                while not task.done():
                    if maint.done() and not stopping:
                        maint.result()  # Propagate maintenance failure; never report healthy.
                    if stop_requested(path, record) and not stopping:
                        stopping = True
                        record["state"] = "draining"
                        maintenance_stop.set()
                        worker.stop()
                    if worker.worker_id is not None:
                        record["workerId"] = worker.worker_id
                        if not stopping:
                            record["state"] = "running"
                    write_registration(path, record)
                    await asyncio.sleep(0.25)
                await task
            finally:
                maintenance_stop.set()
                worker.stop()
                # Wait for in-flight jobs and synchronous maintenance before exit.
                if not task.done():
                    await task
                await asyncio.gather(maint, return_exceptions=True)
            record["state"] = "stopped"
    except BaseException as exc:
        record["state"] = "failed"
        record["errorType"] = type(exc).__name__
        raise
    finally:
        write_registration(path, record)
        if engine is not None:
            engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("component", choices=sorted(WORKER_COMPONENTS))
    parser.add_argument("registration")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(run_managed_worker(Settings(), args.component, args.registration))
    except Exception as exc:
        # A DB exception may include a DSN. Log the type, never connection details.
        print(f"Owned worker failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
