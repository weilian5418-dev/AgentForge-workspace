# Local development helpers

Scripts under `environment/` help sync the project virtualenv and run tools. They are **not** the product runtime and do not replace `uv` on PATH.

## Prerequisites

- Python **3.13** (see `.python-version`)
- [`uv`](https://github.com/astral-sh/uv) on `PATH`, or set `AGENTFORGE_UV` to the executable
- Optional: PostgreSQL for real DB checks; Docker only if you build/run the renderer image

No hardcoded author-machine paths are required. Optional cache: set `UV_CACHE_DIR`, or place a cache at `../AgentForge-Tools/uv-cache` next to the repo if you already use that layout.

## Commands

From the **repository root**:

```powershell
.\environment\dev.ps1 sync --locked
.\environment\dev.ps1 run python --version
.\environment\dev.ps1 run pytest --version
.\environment\dev.ps1 run agentforge doctor
```

Equivalent without the wrapper:

```powershell
uv sync --locked
uv run agentforge doctor
```

## Environment verification

Baseline checks (imports, FastAPI validation, OpenAPI, Markdown/PPTX helpers):

```powershell
.\environment\dev.ps1 run python environment/verify.py
```

Optional database / renderer checks take **explicit** container or image names — there is no fixed default container name:

```powershell
.\environment\dev.ps1 run python environment/verify.py --database-container <your-pg-container> --renderer-image <your-renderer-tag>
```

Results go to `environment/results/` (gitignored). Isolation schemas such as `af_envcheck_*` are temporary and cleaned up by the verifier. This path may use an admin connection for verification only; the application still uses split roles (`agentforge_api` / `driver` / `worker` / `migrator`).

## Renderer image (optional)

```powershell
docker build --pull=false -f environment/Dockerfile.renderer -t agentforge-renderer:local environment
```

Pinned digests / notes: `environment/images.json`. Missing tools → `unsupported` / `not_run`; do not treat a lucky local PNG as full document acceptance.

## Health vs readiness (app)

| Check | Role |
| --- | --- |
| `agentforge doctor` | Config only; never auto-repair or start services |
| `/api/v1/health` | API process alive |
| `/api/v1/ready` | Admission + DB (+ components when required) |
| `/api/v1/capabilities` | Declared tooling; not product login proof |

See root [README.md](../README.md) for migrate / grants / worker order.

## Historical note

Older notes that mentioned absolute paths such as `D:/developTools` or “business not implemented” referred to an early host setup. Prefer PATH-based `uv`, project `.venv`, and configurable env vars going forward.
