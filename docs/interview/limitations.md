# Limitations and three real defects

## Current support boundary

| Area | Status |
| --- | --- |
| Formal CLI delivery loop | Supported for demo when DB/worker/products are ready |
| Host terminal commands | Default **disabled** |
| Builtin executor | Default **off**; not a T0 external product |
| MCP | Streamable HTTP client path; stdio/OAuth **unsupported** |
| Product `--resume` | Insufficient alone for “full session restore” claims |
| hardCost money budget | Refused without trusted pricing |
| Worktree isolation | File separation only — not OS sandbox |
| DR / multi-region | Not interview-certified |

Deferred product work (Cursor/Codex/Aider adapters, full PTY, deep sub-agents, etc.) stays out of the demo claim set until evidenced. See plan §9.

## Three real problems (with regression)

### 1. hardCost settled as zero without pricing

- **Symptom:** Budget hard-cost path could look “settled” at amount 0 when tokens were known but money was not.
- **Fix direction:** Refuse hard-cost dispatch without trusted pricing; never invent cash zero for “unmeasured”.
- **Where:** `src/agentforge/models/gateway.py`; audit trail in `docs/reviews/2026-11-11-D01-D04.md`.
- **Interview:** Show refusal / `unknown` cost in eval records rather than a fake $0.

### 2. Stop evidence / quiescence over-claimed

- **Symptom:** Clients or adapters could treat incomplete stop proof as success; inspect paths risked hardcoded `writesQuiesced=True`.
- **Fix direction:** ProcessSupervisor returns `None` when unproven; adapters surface unknown; freeze blocked without facts.
- **Where:** `src/agentforge/adapters/process_supervisor.py`, adapter `inspect_execution`; D06 stop claim fields in reviews.
- **Interview:** Demo an inspect response with unknown children/writes and explain why freeze waits.

### 3. Control interrupts swallowed as tool errors

- **Symptom:** Broad exception handling around tools could convert LangGraph interrupts into ordinary failures, breaking native approval.
- **Fix direction:** Re-raise interrupt control exceptions from the tool broker path; cover with tests.
- **Where:** `src/agentforge/builtin/tool_broker.py` and related unit tests.
- **Interview:** Approval is a control-plane event, not a model “tool oops”.

### Adjacent test debt that bit CI

Registry grew `builtin_agent` while a unit test still expected five adapters only — expectations must track the registry, not the other way around (`docs/reviews/2026-11-21-backend-implementation-audit.md`).

## Messaging rules

- Do not call offline fixture runs “real dual-agent execution”.
- Do not claim exactly-once external side effects.
- Do not claim percentage efficiency gains from a single success trial.
- Personal contribution notes belong in `decisions.md` (edit before the interview).
