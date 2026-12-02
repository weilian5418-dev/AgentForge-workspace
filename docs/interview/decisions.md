# Decisions and trade-offs

## PostgreSQL queue + Outbox

**Decision:** Persist business facts and outbox rows in one transaction; workers claim with expiry and reclaim.

**Why:** Crash mid-dispatch must not lose “intent to send” or double-apply blindly. Reclaim after lease expiry is expected.

**Say in interview:** Outbox gives **at-least-once** delivery. Idempotency keys and confirm-with-token cut duplicate side effects. Uncontrollable external HTTP/product APIs are **not** exactly-once — say so.

**Alternative:** Separate broker (Kafka/NATS) with dual writes — higher scale, harder consistency story for a local control plane.

Evidence: `test_outbox_reclaim_after_crash_and_old_token_rejected` in `tests/integration/test_be02_persistence.py`.

## LangGraph interrupts

**Decision:** Control interrupts (`interrupt()` / `GraphInterrupt`) must propagate; tool brokers must not swallow them as ordinary tool failures.

**Why:** Native approval and human gates depend on the framework seeing the interrupt.

**Cost:** Every `except Exception` near tools is a foot-gun; tests must cover interrupt paths.

## hardCost vs tokens

**Decision:** ModelGateway **refuses** hard-cost dispatch when trusted pricing is missing; never settle money as `0` to mean “unknown”.

**Why:** Early audits found zero-amount “success” that looked like free calls.

**Interview line:** Token grants ≠ cash. External product-native models may sit outside the platform ledger → report `unknown`.

## Host terminal default off

**Decision:** Arbitrary host PowerShell stays disabled unless explicitly enabled; structured work uses Runner profiles + tickets.

**Why:** Interview and default installs should not equate “agent can code” with “agent owns the host shell”.

## Stop / inspect honesty

**Decision:** `writesQuiesced` / `childrenRunning` may be `None` when the supervisor cannot prove the fact (partial Job Object / process-group support). Freeze must respect unknown.

**Why:** Invented quiescence is worse than a blocked freeze in a delivery system.

## Worktrees ≠ OS isolation

**Decision:** Platform worktrees separate candidate files; they do not sandbox CPU, network, or credentials by themselves.

**Say clearly:** Need Runner/container profiles and grants for stronger boundaries; do not oversell.

## Personal contribution / AI use (fill in)

Record your own choices here before the interview (examples to edit):

- Choices you made: …
- Fixes you verified: registry `builtin_agent` expectations; EvaluationResult `code`/`detail`; interrupt propagation; supervisor inspect honesty; interview_demo sample.
- AI assistance: used Cursor agents for scaffolding and regression; you reviewed diffs, ran tests, and own the support claims.

Do not claim unmeasured speedups or unrun dual-product series.
