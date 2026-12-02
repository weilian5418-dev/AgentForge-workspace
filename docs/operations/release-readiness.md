# 发布准入与环境检查

发布状态入口：`agentforge qa status --json`。诊断入口：`agentforge doctor`、`agentforge components status --json` 和 `/api/v1/ready`。

## 判定边界

当前状态接口保守返回 `needs_verification`，`releaseAdmissionPassed`、`releaseEligible` 和 `published` 均为 `false`。源码实现、单元测试、进程存活与完整发布验收是不同的检查范围。

完整发布验收仍需绑定固定候选并提供以下证据：

- 两个外部产品的完整交付流程，包括原生审批、独立审核和中断恢复。
- 必需故障矩阵的实际执行结果。
- 隔离空目标数据库恢复及 RPO / RTO 测量。
- 真实容量目标与效果评测。
- 操作者对发布候选和运行环境的确认。

## 数据库版本

源码当前期望 Alembic revision 为 `20261115_0030`。实际状态以配置数据库的实时检查为准，不以文档中的旧环境记录代替探测。

状态接口保留的 `documentedEnvironmentLag` 是 **2026-11-15 的历史观察**：当时日常库 `agentforge` 为 `20261111_0009`，隔离库 `agentforge_t0` 为 `20261115_0030`。该字段不表示当前机器的数据库状态。

数据库落后时应先备份，在维护窗口使用 migrator 凭据执行迁移，再按部署角色核对 grants 与 readiness。禁止通过 `stamp`、只改版本号或让 API 自动迁移来绕过检查。

具体命令见 [安装、升级与恢复](lifecycle.md) 和 [受控执行](controlled-execution.md)。
