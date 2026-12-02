# Demo script

Timezone for recordings: **Asia/Shanghai**. Prefer CLI. Keep offline and real lanes labeled.

## A. Offline (always works)

1. Show starter gaps in `samples/interview_demo/workspace/src/items_api/`.
2. Run:

```powershell
uv run python samples/interview_demo/scripts/expect_starter_failure.py
```

3. Optional pass-path (label **offline_fixture**, not dual-product):

```powershell
uv run python samples/interview_demo/scripts/apply_reference_fix.py
uv run python samples/interview_demo/scripts/verify_offline.py
```

4. Revert workspace to starter before committing or before a real product demo.

Checklist: `samples/interview_demo/scripts/demo_checklist.md`.

## B. Real products (when authorized)

Short talk track — expand IDs from `--json` only:

1. `doctor` / health / ready / capabilities — explain the three layers.
2. Directory grant + `project register`.
3. `run create` (team mode) with goal from `task-spec.md`.
4. `propose` → `assign` (Role A/B bindings) → `decide --decision approve`.
5. `prepare` → stage activity; show outbox/worker if asked.
6. Stop/inspect: if quiescence unknown, **refuse** freeze narrative.
7. Freeze → checks → record **reviewer principal** → one directed rework if needed.
8. `select-integration` → `integrate` → `accept` on the **same** manifest hash.
9. Fill `samples/interview_demo/evidence/RECORD.json` (redacted).

Failure case: replay control / check failure — `samples/interview_demo/failure-case.md`.

## C. Backup recording

Keep a short video of the offline path (and, separately, a real-product path if you have one). Filename or description must include environment, time, and lane. Offline video must not be titled as live dual-agent execution.

## D. What to say if something fails live

- Network / login: switch to labeled recording; do not hand-edit DB to green.
- Ready 503: read `reason` (admission, DB, missing components).
- hardCost errors: expected without trusted pricing; show token-only or unknown cost.
