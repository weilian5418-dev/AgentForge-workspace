# Interview demo checklist

Use this while presenting. Prefer CLI/API over the UI.

## A. Offline fixture (always runnable)

- [ ] `uv run python samples/interview_demo/scripts/verify_offline.py` fails on starter (expected).
- [ ] After a completed candidate is placed in `workspace/`, the same script exits 0.
- [ ] Label evidence `lane=offline_fixture` — not real dual-product execution.

## B. Real products (when authorized)

1. [ ] `agentforge doctor` / readiness: DB + queue + admission separately understood.
2. [ ] Directory grant + `agentforge project register` for the demo root.
3. [ ] `agentforge run create` with goal from `task-spec.md`.
4. [ ] `run propose` → review plan → `run assign` → `run decide --approve`.
5. [ ] `run prepare` then stage dispatch for Role A / Role B worktrees.
6. [ ] Stop / inspect: do **not** accept freeze if `childrenRunning` / `writesQuiesced` are unknown.
7. [ ] Freeze candidates → verify checks → record reviewer principal → one directed rework if needed.
8. [ ] `run select-integration` → `run integrate` → `run accept` on the **same** manifest.
9. [ ] Fill `evidence/RECORD.json` (from template); redact secrets.

## C. Failure case

- [ ] Reproduce one case from `failure-case.md`.
- [ ] Show readable platform code/message and whether a human decision was required.

## D. Recording (optional)

- [ ] Short video labeled with environment, time (Asia/Shanghai), and whether products were live.
- [ ] Offline fixture video is not labeled as real product execution.
