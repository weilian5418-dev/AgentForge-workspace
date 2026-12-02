# D17 builtin executor sample

Optional platform builtin executor (`productKind=platform_builtin`). **Default off.**

This sample is a **controlled fixture** for the formal D08→D09→authorize→Runner→D10 path. It is not proof that BE-13 is enabled in a release, and it does **not** count toward the two-external-product T0 requirement.

## Layout

| Path | Role |
| --- | --- |
| `code/alpha/add.py` | Small function under test |
| `code/tests/test_add.py` | Failing-then-fixable check (host pytest is **not** auto-run by builtin; use registered Runner checks) |
| `markdown/summary.md` | Structured Markdown draft for propose_write |
| `builtin-profile.disabled.json` | Opt-in profile snapshot with `enabled: false` |

## Passive commands (no model / no worker)

```powershell
uv run agentforge builtin status --json
uv run agentforge builtin profile validate --config samples/d17/builtin-profile.disabled.json --json
```

## Enabling (explicit)

1. Set `AGENTFORGE_BUILTIN_EXECUTOR_ENABLED=true` only after reviewing grants/budget/Runner scope.
2. Register an enabled profile with a real `providerProfileRef` (credential ref, not a key).
3. Use normal Run assignment / confirm / message delivery — there is **no** `/builtin/run(prompt)` bypass.
4. Approve concrete `builtin.file.*` actions; reject at least one out-of-scope write in acceptance.

Deep Agents and delegation remain **disabled** in this release (`deepAgents=false`, `maxDepth=0`).
