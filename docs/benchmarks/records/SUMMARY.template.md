# Interview evaluation summary

**Scope (required):** e.g. `1 task × 2 arms × 1 smoke` or `3×2×3 incomplete — only T1 done`.

**Series id:**  
**Operator principal:**  
**Timezone:** Asia/Shanghai  
**Matched configs across arms:** yes / no — if no, treat as scheme comparison only.

## Trial index

| trialId | taskId | arm | repeat | status | wallTimeSeconds | costStatus | interventions | reworks |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | unknown | | |

Link each row to `trials/TRIAL-….json`. Include failures and aborts.

## Aggregates (from the index only)

| Arm | attempted | passed | pass rate | median wall time | cost |
| --- | --- | --- | --- | --- | --- |
| single | | | | | unknown or observed |
| dual | | | | | unknown or observed |

Do not compute “% improvement” unless n and matched configs justify it; prefer raw counts.

## Conclusions (cite trial ids)

1. …
2. …

Allowed: dual slower/costlier on these tasks; single enough for T1; cost unknown because hardCost/pricing unavailable.

## Non-claims

- Offline `apply_reference_fix` is not an architecture arm.
- Platform token ledger ≠ full vendor cash spend.
- `--resume` alone ≠ proven full product session restore.
