# Interview evaluation (Batch 5)

Small **controlled** comparison for interview evidence: single-agent vs dual-agent delivery on fixed tasks. Every claim must point at a redacted trial record under `docs/benchmarks/records/`.

This document is a **protocol**, not a completed experiment. Empty or partial series must declare their scope; do not invent pass rates or cost savings.

## 1. What is being compared

| Arm | Meaning | Required fields |
| --- | --- | --- |
| `single` | One external product / one role owns the whole task | `productId`, adapter, model-or-config label, profile hash if available |
| `dual` | Two products / Role A + Role B as in `samples/interview_demo` | Same fields **per role** |

If the two arms use different models, prices, or host vs container profiles, report them as **two concrete schemes**, not as a pure “architecture” win for multi-agent.

Platform builtin (`productKind=platform_builtin`) is **not** a substitute for an external product arm unless the write-up explicitly labels it as a fixture-only arm.

## 2. Fixed task set

Default target (workload permitting): **3 tasks × 2 arms × 3 repeats** = 18 trials. Shrink only with an explicit scope note (example: “1 task × 2 arms × 1 smoke”).

| Task ID | Source | Acceptance |
| --- | --- | --- |
| `T1-items-api` | `samples/interview_demo/` + `task-spec.md` | `scripts/verify_offline.py` exit 0 on the frozen candidate; optional full CLI accept on same manifest |
| `T2-doc-python-fix` | `samples/d18/` doc-python-fix fixture / plan shape | Case rubric or documented check from the frozen plan; do not treat `execute=false` as a pass |
| `T3-operator-choice` | One additional bounded task frozen before the series (path + SHA of starter + verify command recorded in the trial) | Same frozen verify command for all repeats |

Before the series starts, freeze for each task:

- starter commit / content hash
- dependency set (Python/uv lock note if used)
- verify command verbatim
- resource limits (time budget, max directed reworks = 1 unless noted)
- abort rules (budget block, stop/inspect unknown → do not freeze, operator abort)

## 3. Trial procedure

1. Reset to the frozen starter (clean worktree / copy).
2. Record environment: OS, agentforge version, alembic revision, arm config.
3. Run the arm to completion or abort under the frozen rules.
4. Run the **same** verify command; bind result to candidate / integration / manifest hashes when the platform path is used.
5. Log human interventions (approve, reject, directed rework, manual patch) with **principal id**, not a display nickname alone.
6. Fill one `records/trials/TRIAL-*.json` from the template (redacted).
7. Never delete failed trials from the denominator.

Offline fixture applications (`apply_reference_fix.py`) are **not** single- or dual-agent trials. Keep them out of pass-rate tables or label `arm=offline_reference` and exclude from architecture comparison.

## 4. Metrics

Compute only from the trial set declared in the summary:

| Metric | Definition |
| --- | --- |
| Pass rate | `passed_verify / attempted` (attempted includes aborts and failures) |
| Wall time | Operator-visible start → verify finished (or abort), seconds |
| Usage / cost | Platform ledger tokens and/or money when trusted; else `unknown` |
| Human interventions | Count of confirmations, reworks, and manual edits after start |
| Defects found | Distinct failing checks or review findings before final pass |
| Rework rounds | Directed rework orders opened (cap usually 1 for interview demo) |

Rules:

- Missing cost → **`unknown`**, never `0`.
- Do not publish “X% faster” from a single success.
- Prefer medians + raw trial ids over a single mean when n is small.
- Dual slower/costlier is an allowed outcome; explain with role split, review, or integrate overhead.

## 5. Cost and budget honesty

Platform `ModelGateway` **refuses** `hardCost` dispatch when trusted pricing is unavailable (zero-amount hard-cost reserve is not allowed). Token budgets and grant/authz are not the same as cash spend on external product-native models.

When presenting:

- Say what the platform **did** control (grants, token reserve, admission).
- Say what remains **outside** the ledger (product-bundled models, unmetered vendor usage).
- If money was not observed, write `costStatus: unknown` and omit currency fields.

Cross-check: `src/agentforge/models/gateway.py` hard-cost refusal; budget account `hard_cost_enabled` + price version requirements.

## 6. Reporting

1. Copy `records/SUMMARY.template.md` → `records/SUMMARY.md` (local / redacted commit).
2. Link every sentence in “Conclusions” to trial ids.
3. State task boundary: which tasks dual-agent helped, which it did not, and whether configs were matched.
4. Keep credentials, private session transcripts, and raw API keys out of `records/`.

## 7. Acceptance for this batch artifact

- Protocol + templates exist and match the rules above.
- A third party can add trials without changing metric definitions.
- Incomplete runs can still be shown with an honest scope line.

Filled trial JSON and SUMMARY with real product data are **optional** until a series is run; do not fabricate them for the interview repo.
