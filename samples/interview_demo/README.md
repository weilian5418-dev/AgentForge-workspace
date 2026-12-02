# Interview demo (Batch 4)

Fixed demo for the platform delivery loop: **two external products**, one small Python API task, formal **CLI/API** (not UI), plus an **offline fixture** that does not claim to be real product execution.

## Boundaries

| Lane | What it proves | What it does not prove |
| --- | --- | --- |
| `offline_fixture` | Task contract + verify script; starter fails, reference/candidate can pass | Dual-product adapters, stop/freeze honesty, Outbox, acceptance binding |
| `real_products` | Project grant → plan → assign → prepare → stages → freeze → check → review → integrate → accept | Full product session resume from `--resume` alone; monetary cost if pricing unknown |

Do not label an offline pytest video as real dual-product execution. Evidence uses `evidence/RECORD.template.json` → `RECORD.json` (no credentials, no private sessions).

## Layout

| Path | Role |
| --- | --- |
| `task-spec.md` | Goal, Role A/B split, done criteria |
| `failure-case.md` | Real failure scenarios + recording rules |
| `workspace/` | **Starter** (intentionally incomplete; tests fail) |
| `reference/` | Local fix for offline pass-path only — not a product transcript |
| `scripts/verify_offline.py` | `pytest` acceptance on `workspace/` |
| `scripts/expect_starter_failure.py` | Asserts starter still fails |
| `scripts/apply_reference_fix.py` | Copies `reference/` → `workspace/` (offline only) |
| `scripts/demo_checklist.md` | Live demo checklist |
| `evidence/RECORD.template.json` | Redacted evidence fields |

Role A owns **pagination** (`list_items`). Role B owns **validation** (`validation.py` / create rejects). One directed rework after a recorded reviewer decision is in scope.

## Offline fixture (always)

From the repo root:

```powershell
# Starter must fail
uv run python samples/interview_demo/scripts/expect_starter_failure.py

# Optional: apply local reference (NOT a product run)
uv run python samples/interview_demo/scripts/apply_reference_fix.py
uv run python samples/interview_demo/scripts/verify_offline.py
```

Restore the starter by reverting `workspace/src/items_api/` (git) after the offline pass demo.

## Real products (authorized environment)

Prerequisites: DB migrated, API + worker as needed, directory grant, two product profiles bound to Role A / Role B. Prefer `host_authorized` only when host pytest/Runner checks are required and granted.

Sketch (IDs come from `--json` responses; do not invent versions):

```powershell
uv run agentforge project register --help
uv run agentforge run create --project-id <projectId> --goal "interview_demo: pagination + validation + tests" --mode team --execution-profile host_authorized --json
uv run agentforge run propose --run-id <runId> --json
uv run agentforge run assign --run-id <runId> --plan-version <n> --binding "roleA=<profileA>" --binding "roleB=<profileB>" --json
uv run agentforge run decide --run-id <runId> --decision approve --confirmation-request-id <id> --plan-version <n> --plan-hash <hash> --assignment-version <n> --gate-policy-version <n> --status-version <n> --json
uv run agentforge run prepare --run-id <runId> --json
uv run agentforge stage list --run-id <runId> --json
uv run agentforge git freeze-snapshot --help
uv run agentforge run select-integration --help
uv run agentforge run integrate --help
uv run agentforge run accept --help
```

Stop / inspect before freeze: if `childrenRunning` or `writesQuiesced` are unknown/absent, **do not** treat freeze as proven. Replay a control request once (`failure-case.md`) and show the readable platform outcome.

Fill `evidence/RECORD.json` with products, versions, hashes, reviewer principal, and `lane=real_products`.

## Acceptance

- Another person can follow this README + `task-spec.md`.
- Checks and accept bind the **same** frozen candidate / integration / manifest.
- Failure reasons are readable without hand-editing the DB.
- Offline fixture and real product lanes stay labeled separately.
