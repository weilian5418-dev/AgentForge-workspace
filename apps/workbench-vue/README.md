# AgentForge 工作台

Vue 3 + TypeScript 前端，通过 HTTP API 与 SSE 连接 AgentForge 后端。开发地址为 `http://127.0.0.1:5174/workspace`，Vite 将 `/api/v1` 代理至 `http://127.0.0.1:8765`。

## 启动

需要 Node.js 22.12+、pnpm，以及已完成配置和数据库迁移的后端。后端准备步骤见 [根目录 README](../../README.md)。

在仓库根目录执行：

```powershell
cd apps/workbench-vue
pnpm install --frozen-lockfile
pnpm dev
```

Windows 下，在安装依赖后也可以从仓库根目录启动前后端：

```powershell
.\scripts\frontend\start-dev.ps1
```

脚本复用已有服务，缺少服务时后台启动 API 和工作台，日志位于 `output/integration/services/`。迁移与 worker 由操作者单独管理。若已有 API 拒绝前端 Origin，请在后端 `.env` 的 `AGENTFORGE_ALLOWED_ORIGINS` JSON 数组中加入 `http://127.0.0.1:5174` 后重启 API。

页面默认使用真实 API，通过本地 handoff 获取凭据并仅保存在内存中。连接失败时可以在“设置 → 服务连接”重试；API 密钥留空时获取本地凭据。不要把密钥写入前端环境变量。

## 构建与测试

在本目录执行：

```powershell
pnpm typecheck
pnpm test:unit
pnpm build
```

浏览器测试需要先安装 Chromium：

```powershell
pnpm exec playwright install chromium
pnpm test:visual
pnpm test:workflow
```

测试配置会启动或复用本地 Vite 开发服务器；已有服务必须启用 reference 模式，CI 使用独立服务器。浏览器报告、截图和 trace 均为本地产物，不提交仓库。

## 设计预览

```powershell
pnpm dev --mode reference
```

`.env.reference` 中的 `VITE_ENABLE_REFERENCE=true` 只启用预览入口。显式访问 `?reference=1` 才使用演示数据，普通 URL 仍使用真实 API。

```powershell
pnpm build:reference
```

预览测试检查页面渲染、字体加载和横向溢出，不依赖历史设计截图。

## 更新接口类型

从后端导出 OpenAPI，再生成 TypeScript 类型：

```powershell
# 仓库根目录
uv run agentforge export-contracts
Copy-Item schemas/openapi.json apps/workbench-vue/src/data/contracts/contract-snapshot.json

cd apps/workbench-vue
pnpm exec openapi-typescript src/data/contracts/contract-snapshot.json -o src/data/contracts/api.generated.ts
pnpm typecheck
```

后端与前端的测试分别验证各自行为；外部 Agent 完整执行、模型调用及交付验收需要可用的 worker、授权和实际运行证据。
