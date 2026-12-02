# D18 evaluation / capacity samples

Fixed fixtures and plans for BE-19 evaluation scaffolding. **Default: do not execute real products or paid models.**

## Fixture

`fixtures/doc-python-fix.txt` bytes are exactly:

```text
documentation fixture: bounded Python fix case v1
```

SHA-256: `0e2380520b4d3fb867ad47b0d9bb54dc02f0c509beb334ece055dc6084e68b76`

## Passive commands

```powershell
uv run agentforge eval plan --case doc-python-fix-v1 --json
uv run agentforge eval report --plan-id <id> --json
uv run agentforge capacity plan --layer control_plane --json
uv run agentforge observability status --json
```

`execute=false` / `not_authorized` plans must not start trials. Blocked multi-product cases remain in the planned denominator.
