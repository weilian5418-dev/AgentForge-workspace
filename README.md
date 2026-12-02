# AgentForge

本地多 Agent 任务交付平台。通过工作台、CLI 或 API 完成项目授权、任务规划、执行分工、候选产物检查、集成与验收，使用 PostgreSQL 持久化状态，并通过 Outbox 和队列驱动任务。

后端使用 Python 3.13、FastAPI、SQLAlchemy、Procrastinate 和 LangGraph；前端使用 Vue 3、TypeScript 和 Vite。

## 界面设计预览

以下为工作台设计图，展示主要交互与页面布局。实际功能和支持范围以当前代码及运行说明为准。

### 工作台概览

集中查看项目上下文、进行中的任务和待处理事项。

![AgentForge 工作台概览设计图](docs/images/01-overview.png)

### 任务创建与角色分工

填写目标、选择参考资料，并配置执行角色与工作范围。

![AgentForge 任务创建与角色分工设计图](docs/images/02-new-task.png)

### 执行协作与产物检查

在同一工作区查看 Agent 对话、执行依赖、审批请求和文件差异。

![AgentForge 执行协作与产物检查设计图](docs/images/03-execution.png)

### 交付与验收

核对交付摘要、变更和检查记录，再确认验收或提出修改要求。

![AgentForge 交付与验收设计图](docs/images/04-delivery-review.png)

## 环境要求

- Python 3.13 和 [uv](https://github.com/astral-sh/uv)。
- PostgreSQL 16（与 CI 一致），运行前完成建库、角色配置和迁移。
- 运行工作台时需要 Node.js 22.12+ 和 pnpm。
- Docker、外部 Agent 产品和模型凭据按功能选配。

## 启动后端

在仓库根目录执行：

```powershell
uv sync --locked
Copy-Item .env.example .env
```

编辑 `.env`，配置数据库连接和本地运行参数。配置示例：

```dotenv
AGENTFORGE_DATABASE_URL=postgresql+psycopg://agentforge_api:YOUR_PASSWORD@127.0.0.1:5432/agentforge
AGENTFORGE_QUEUE_DATABASE_URL=postgresql+psycopg://agentforge_driver:YOUR_PASSWORD@127.0.0.1:5432/agentforge
```

首次使用数据库时：

1. 创建项目数据库，使用管理员连接执行 [roles.sql](deploy/postgres/roles.sql)。其中的开发密码须按环境替换。
2. 在独立终端临时设置 migrator 连接并运行迁移：

   ```powershell
   $env:AGENTFORGE_DATABASE_URL = "postgresql+psycopg://agentforge_migrator:YOUR_PASSWORD@127.0.0.1:5432/agentforge"
   uv run alembic upgrade head
   ```

3. 使用管理员连接在项目数据库执行 [grants.sql](deploy/postgres/grants.sql)。
4. 关闭迁移终端，在新终端中使用 `.env` 的 API / driver 连接运行服务。当前迁移 head 为 `20261115_0030`。

```powershell
uv run agentforge init
uv run agentforge doctor
uv run agentforge start
```

API 默认地址为 `http://127.0.0.1:8765`。只有 `/api/v1/health` 允许匿名访问；`init` 生成的本地凭据保存在 `.agentforge/credentials/`。

需要处理队列任务时，另外启动受控 worker：

```powershell
uv run agentforge components start queue-worker --json
uv run agentforge components start graph-driver --json
uv run agentforge components status --json
```

API 启动不会自动建库或迁移。`/api/v1/health` 表示进程存活，`/api/v1/ready` 表示依赖与准入状态，`/api/v1/capabilities` 提供组件和工具能力快照。

## 启动工作台

```powershell
cd apps/workbench-vue
pnpm install --frozen-lockfile
pnpm dev
```

打开 `http://127.0.0.1:5174/workspace`。Vite 将 `/api/v1` 请求代理至后端，凭据通过本地 handoff 获取并保存在内存中。

Windows 下也可以在安装前后端依赖、配置好数据库后，从仓库根目录执行：

```powershell
.\scripts\frontend\start-dev.ps1
```

脚本检查并复用已有服务，缺少服务时启动 API 和工作台；日志写入 `output/integration/services/`。数据库迁移和 worker 单独管理。更多配置见 [前端说明](apps/workbench-vue/README.md)。

## 开发与验证

后端：

```powershell
uv run ruff check src tests scripts migrations
uv run ruff format --check src tests scripts migrations
uv run mypy src
uv run pytest -m "not integration"
uv run agentforge export-contracts
uv build
```

集成测试使用独立数据库，仅在设置 `AGENTFORGE_TEST_DATABASE_URL` 后运行。CI 在隔离 PostgreSQL 中检查迁移、角色权限和持久化。

前端：

```powershell
cd apps/workbench-vue
pnpm typecheck
pnpm test:unit
pnpm build
```

浏览器测试、设计预览模式和接口类型生成见 [前端说明](apps/workbench-vue/README.md)。

## 目录结构

```text
apps/workbench-vue/  Vue 工作台、前端测试和静态资源
src/agentforge/      API、CLI、领域逻辑和运行时
tests/              后端单元、契约、集成测试与 fixtures
migrations/         Alembic 数据库迁移
schemas/            导出的 OpenAPI、JSON Schema 与契约样本
deploy/postgres/    数据库角色和权限脚本
scripts/            开发启动、契约导出、CI 与发布辅助脚本
environment/        本地环境辅助脚本和可选渲染镜像
docs/operations/    运维流程、受控执行和发布限制
```

## 运行边界

- Git worktree 用于工作区分离，不提供操作系统级隔离。
- 外部 Agent、模型和工具服务需要独立授权；内置执行者默认关闭。
- Outbox 按至少一次投递设计，业务逻辑负责幂等，外部调用不保证恰好一次。
- 同一 `executionRef` 的启动、停止与检查需要同一个持有进程句柄的控制 worker；默认启用单控制 worker 约束。
- 进程退出、API 存活或测试通过不等于完整交付验收。发布和恢复仍需相应证据与门禁。

参见 [安装、升级与恢复](docs/operations/lifecycle.md)、[受控执行](docs/operations/controlled-execution.md) 和 [发布准入说明](docs/operations/release-readiness.md)。本地环境辅助命令见 [environment/README.md](environment/README.md)。
