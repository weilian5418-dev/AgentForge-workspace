# D16 / BE-18 支持矩阵

日期：2026-11-14（Asia/Shanghai）。与运行时 `GET /api/v1/tool-capabilities` 及代码路径对齐。

图例：`supported` = 有真实实现与自动化证据；`partial` = 代码路径存在但缺沙箱/联调证据；`unsupported` = 明确拒绝或未实现；`not_run` = 本环境未执行。

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| MCP client（平台受控） | supported | 登记 → prepare → decide → outbox `mcp.operation.v1` → connector |
| Streamable HTTP transport | supported | SDK `streamable_http_client`；`samples/d16` + `test_d16_group_b` |
| tools/list 有界目录 | supported | 页数/工具数上限；碰撞拒绝 |
| tools/call（已批准） | supported | 票据 HMAC；armed 后事务外调用 |
| platform_tool 授权账本 | supported | `PlatformActionAuthorizationRow`；**无** `native_confirmed` 伪造 |
| 原生审批账本与确认门槛 | implemented | D04 账本/native 确认门槛仍在；**具体产品是否支持原生审批以该产品能力证据为准**，本矩阵不表示真实产品审批已接通 |
| 网络策略（登记时） | supported | 禁 userinfo/metadata/非 HTTPS remote；loopback 需显式允许 |
| 静态凭据 secretRef | partial | 进程内测试 store；生产安全后端未接线 |
| OAuth / PRM 发现 | unsupported | `AUTH_FLOW_UNSUPPORTED` |
| stdio transport | unsupported | 无 `fully_sandboxed` 执行 profile；拒绝裸 subprocess |
| Job Object 单独宣称沙箱 | unsupported | 明确不足；需 token/ACL/网络证据 |
| 反向 sampling/elicitation/roots | unsupported | callbacks 默认拒绝 |
| list_changed | supported（失效） | 使 snapshot/bindings stale，不自动批准新 schema |
| cancel / reconcile | supported | 取消意图持久化；armed 后 unknown **不**自动重发 |
| 预算 verified_free | supported | 未知价格硬拒绝 |
| 通用预算 subject 迁移 | partial | 组 B 桥接；完整 subject_kind 账本未改表 |
| 真实 PostgreSQL claim/once | executed（隔离库） | `agentforge_t0` @ `20261114_0022`；`tests/integration/test_d16_persistence.py` 7 passed；业务库未动 |
| 部署路径 E2E（register→call） | executed（协议 fixture） | `samples/d16` + `test_d16_deployment_path` 1 passed；非生产 MCP 目标 |
| 外部产品原生 MCP 流量拦截 | unsupported | 与平台可控调用明确区分 |
| 作为 MCP server 对外服务 | unsupported | AgentForge 是受控 client，不是 MCP server |

运行时查询：

```powershell
uv run agentforge tools capabilities --json
```
