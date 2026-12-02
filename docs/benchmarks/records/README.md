# Redacted evaluation records

Protocol: [`../interview-evaluation.md`](../interview-evaluation.md).

## Layout

```text
records/
  README.md                 # this file
  TRIAL.template.json       # copy → trials/TRIAL-<id>.json
  SUMMARY.template.md       # copy → SUMMARY.md after a series
  trials/                   # filled, redacted trial JSON
  raw/                      # optional local-only indexes (gitignored)
```

## How to add a trial

1. Copy `TRIAL.template.json` to `trials/TRIAL-<task>-<arm>-r<n>.json`.
2. Fill frozen inputs, configuration, outcome, cost (`unknown` if unpaid/unmetered).
3. Exclude credentials, private chats, and vendor session dumps.
4. Update `SUMMARY.md` so every conclusion cites trial ids.

## Raw logs

Put machine-local paths, unredacted exports, or screen recordings under `raw/` (ignored by git) or outside the repo. In the trial JSON, store only hashes, run ids, and redacted codes.

## Cost fields

- `costStatus: observed` — only with a trusted meter or invoice pointer (no secrets).
- `costStatus: unknown` — default when ModelGateway hardCost was unavailable or product-native usage is opaque.
- Never write money `0` to mean “not measured.”
