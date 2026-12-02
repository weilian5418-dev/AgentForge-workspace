# AgentForge

Local multi-agent **task delivery backend**: authorize a project, plan and confirm work, run external agent products in isolated workspaces, freeze candidates, check/review, integrate, and record user acceptance — with durable Postgres state, an Outbox-backed queue, and honest stop/inspect evidence.

Stack: **Python 3.13**, FastAPI, PostgreSQL, Procrastinate, LangGraph (where graphs are used). This repo replaced an earlier TypeScript monorepo; `apps/` / `packages/` / pnpm are not used.

## What problem it solves

Coordinating **more than one** coding agent product on one goal without pretending that process exit, UI “stop”, or a single chat session equals a verified delivery. The platform owns grants, budgets, worktrees, stage gates, and acceptance binding; products remain adapters with explicit `unknown` / `unsupported` capabilities.

## Delivery flow (happy path)

```text
directory grant → project register → run create → propose/plan
  → assign → decide(approve) → prepare → stage work
  → stop/inspect (honest) → freeze candidate → check / review
  → optional directed rework → select-integration → integrate → accept
```

Prefer the **CLI/API**. UI is optional and not required for the interview demo.

Crash / stop path: inspect execution facts (`childrenRunning`, `writesQuiesced`) before freeze; if unknown, block freeze — do not hardcode success. Outbox dispatch is **at-least-once**; business idempotency limits duplicate effects. External vendor calls are not exactly-once. Git worktrees are not OS isolation.

## Architecture (core)

| Layer | Responsibility |
| --- | --- |
| API + CLI | Control plane; `/health` ≠ `/ready` ≠ executable stack |
| Postgres | Runs, plans, outbox, leases, stages, evidence |
| Queue worker | Claims outbox / Procrastinate jobs |
| Adapters | External products + optional builtin (default off) |
| Runner | Registered profiles + tickets (no arbitrary host shell by default) |
| ModelGateway | Authorized model calls, grants, budgets; refuses `hardCost` without trusted pricing |

Interview write-ups: [docs/interview/](docs/interview/). Demo sample: [samples/interview_demo/](samples/interview_demo/). Evaluation protocol: [docs/benchmarks/interview-evaluation.md](docs/benchmarks/interview-evaluation.md).

## Quick start

```powershell
# From the repository root (Python 3.13 + uv on PATH)
uv sync --locked
copy .env.example .env   # or cp on Unix; fill DB URLs when ready
uv run agentforge init
uv run agentforge doctor
uv run agentforge start
```

Helper wrapper (resolves project `.venv` / `uv` without machine-specific paths):

```powershell
.\environment\dev.ps1 sync --locked
.\environment\dev.ps1 run agentforge doctor
.\environment\dev.ps1 run agentforge start
```

API default: `http://127.0.0.1:8765`. Only `/api/v1/health` is anonymous.

### Database, roles, migrate, worker

1. Create an isolated Postgres database (never auto-migrate a business DB on start).
2. Apply login roles: `deploy/postgres/roles.sql` (dev/CI passwords only).
3. Migrate with **migrator** credentials temporarily:

```powershell
$env:AGENTFORGE_DATABASE_URL = "postgresql+psycopg://agentforge_migrator:…@127.0.0.1:5432/your_db"
uv run alembic upgrade head
```

4. Apply `deploy/postgres/grants.sql` as a privileged role.
5. Put **api** / **driver** URLs in `.env` (see `.env.example`). Expected Alembic head: `20261115_0030`.
6. Start API (`agentforge start`) and, when dispatch is needed, a queue worker with the driver URL (`agentforge queue` — see CLI help). Ordinary workers must not receive migrator credentials or the internal signing key.

### Health vs ready vs executable

| Signal | Meaning |
| --- | --- |
| `GET /api/v1/health` | Process liveness only |
| `GET /api/v1/ready` | Admission + DB (+ required components in local/hosted) can accept work |
| `GET /api/v1/capabilities` | Tooling/component snapshot; not proof products are logged in |
| `agentforge doctor` | Config diagnosis; does not start services or call models |

API up ≠ database migrated ≠ queue draining ≠ adapters executable.

## Demo (offline vs real)

```powershell
# Offline fixture — starter must fail; not a dual-product run
uv run python samples/interview_demo/scripts/expect_starter_failure.py
```

Real products: follow [samples/interview_demo/README.md](samples/interview_demo/README.md). Label evidence `offline_fixture` vs `real_products`.

## Support boundaries

**In scope for interview demo:** formal CLI delivery loop, stop/inspect honesty, Runner tickets, default-off host terminal, interview sample + eval protocol, isolated Postgres CI.

**Explicit limits:** full product session resume from `--resume` alone; stdio/OAuth MCP; deep sub-agents; claiming exact cash cost when pricing/ledger cannot observe it; treating worktrees as strong sandboxing; production DR certification. Adapter `ProcessSupervisor` keeps live Job/Popen handles in one OS process — keep a **single sticky control worker** for start/stop/inspect of the same `executionRef` (`AGENTFORGE_EXECUTION_SUPERVISOR_SINGLE_WORKER=true` by default).

No real product credentials in CI. Development history D01–D20 lives under `docs/plans/` and `docs/acceptance/` — useful for archaeology, not the visitor entry.

## Configuration

Copy `.env.example` → `.env` (not committed). Prefix `AGENTFORGE_`. `init` writes a local API token under `.agentforge/credentials/`.

```dotenv
AGENTFORGE_DATABASE_URL=postgresql+psycopg://agentforge_api:YOUR_PASSWORD@127.0.0.1:5432/agentforge
AGENTFORGE_QUEUE_DATABASE_URL=postgresql+psycopg://agentforge_driver:YOUR_PASSWORD@127.0.0.1:5432/agentforge
```

## Develop and verify

```powershell
uv run ruff check src tests scripts migrations
uv run ruff format --check src tests scripts migrations
uv run mypy src
uv run pytest -m "not integration"
uv run agentforge export-contracts
```

Integration tests run only when `AGENTFORGE_TEST_DATABASE_URL` is set (CI uses an isolated DB). Environment notes: [environment/README.md](environment/README.md).

## Layout

- `src/agentforge` — service and domain logic
- `tests` — unit / contract / integration
- `migrations` — Alembic
- `schemas` — exported OpenAPI / JSON Schema
- `deploy/postgres` — roles + grants
- `samples/` — fixtures and interview demo
- `docs/interview` — talk track
- `docs/reviews` — implementation audits (not product specs)
- `environment` — local sync helper

Batch history and fix notes: [docs/reviews/](docs/reviews/).
