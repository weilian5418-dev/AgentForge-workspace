# Failure case (interview demo)

Demonstrate a **real** failure the platform handles without hand-editing the database.

## Recommended scenario: duplicate / replayed control request

**Setup:** After a confirmed assignment, re-issue the same idempotent prepare/action (same key) or re-post an already-decided confirmation.

**Expected platform behavior:**

- Second request does not invent a second successful start.
- Response is readable (`already decided`, `idempotent replay`, or equivalent code/message).
- Run ledger remains consistent; no silent double dispatch of stage work.

**Human decision needed when:**

- Outcome is `unknown` / needs reconciliation (worker interrupted mid-flight).
- Stop inspection lacks `childrenRunning` / `writesQuiesced` evidence → freeze must block; do not hardcode success.

## Alternative: check failure

Run `scripts/verify_offline.py` on the **starter** workspace (before agents finish).

**Expected:**

- Non-zero exit, pytest failures named (`empty_name`, pagination length, etc.).
- Treat as blocked candidate — not as accepted delivery.

## Fault injection rules

- Only against isolated demo DB / state dir (never production).
- Do not kill unrelated host processes by name.
- Offline fixture failures ≠ real dual-product execution failures; label evidence accordingly.

## Recording

Copy `evidence/RECORD.template.json` → `evidence/RECORD.json` (gitignored locally if secrets appear). Fill `failureCase` with codes and whether a human decided to retry, handoff, or abort.
