# D14 验收证据（版本化检索与上下文交接）

日期：2026-11-13。对应计划：`docs/plans/D14_版本化检索与上下文交接_详细实现方案_2026-11-13.md`。

## 已实现能力

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| D14-01 契约 | done | `contracts/retrieval.py`, SCHEMA `1.7`, export schemas |
| D14-02 库表/grants | done | 迁移 `20261113_0020`, models, `deploy/postgres/grants.sql` |
| D14-03 actors/scopes | done | `retrieval/actors.py`, `scopes.py` |
| D14-04 sources/capture | done | `sources.py`, `capture.py` |
| D14-05 exclude/extracts/offsets | done | `exclude.py`, `extracts.py`, `offsets.py` |
| D14-06 indexer/retention | done | `indexer.py`, `retention.py`, `repository.py` |
| D14-07 rg/queries/ranking | done | `rg_backend.py`, `queries.py`, `ranking.py` |
| D14-08 symbols/registry | done | Python AST；JS/TS `grammar_not_installed` |
| D14-09 locations | done | `locations.py` + PPTX structured extract（不造 notes） |
| D14-10 slices | done | `slices.py` 再鉴权 / hash / 秘密拒绝 |
| D14-11 invalidation | done | `invalidation.py` |
| D14-12 contexts/budgets | done | `contexts.py`, `budgets.py` |
| D14-13 summaries | done | extractive 默认；无 grant 拒绝对模型 |
| D14-14 transfers + API | done | `transfers.py`, `api/retrieval.py` |
| D14-15 CLI/audit | done | `agentforge retrieval *`, `audit.py` |
| D14-16 故障矩阵单测 | done（单元） | `tests/unit/test_d14_*.py` |
| 队列 intent | done | `retrieval.index_build` 等接入 dispatcher/tasks + `retrieval/worker.py` |
| §20.2 迷你夹具 | done（离线） | `samples/d14/` + `test_d14_vertical_sample.py` |
| PG integration | skip unless env | `tests/integration/test_d14_retrieval_persistence.py` |

## 明确边界（不得用 D14 冒充整包 R16）

- **D13 渲染证据未收口**：PPTX 文字可提取时 `evidence_visual=not_run`；无 LibreOffice/Poppler 时仍不可宣称视觉通过。
- **业务库不自动 migrate**：`20261113_0020` 在仓库中；isolation DB 需显式升级后 integration 才非 skip。
- **§20.2 完整 D10 放行闭环**仍未在真实 Git worktree + stage release 上跑通；现有是 samples 双角色检索/pack 离线证明。
- **API search**：无 ready generation → `INDEX_NOT_READY`；有 generation 无 materialization → `MATERIALIZATION_MISSING`；ready+materialization 时正式返回 hits（literal/path）。不发明命中。
- **pack/summary worker**：`context.pack_build` 需授权 candidates+scopes；`context.summary_build` 需 packId+manifest；缺字段诚实失败，不 silent accept。
- **Tree-sitter JS/TS** 明确 `unavailable`。

## 建议回归命令

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit/test_d14_*.py tests/contracts/test_export.py -q
.\.venv\Scripts\python.exe -m agentforge retrieval check-scope --scope "dir:src/api" --path src/api/x.py --path src/api_keys/y.py --json
.\.venv\Scripts\python.exe -m agentforge retrieval exclude-check samples/d14/fake-secret.env --json
# optional:
$env:AGENTFORGE_TEST_DATABASE_URL="..."; .\.venv\Scripts\python.exe -m pytest tests/integration/test_d14_retrieval_persistence.py -q -m integration
```

## 故障矩阵摘要

详见 `docs/acceptance/D14_fault_matrix_2026-11-13.md`。
