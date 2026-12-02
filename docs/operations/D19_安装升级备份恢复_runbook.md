# AgentForge D19 安装 / 升级 / 备份 / 恢复 / 密钥 Runbook

状态：工程交付草稿。文档与命令存在 ≠ 运维已验收。真实空目标演练、失败升级恢复与密钥负例需另附证据。

## 默认边界

- 默认 **loopback**；系统服务 / 公网 / 定时备份 / 外部 repository 须显式选择。
- `start` / `init` **不会**无条件 `admission=open`；存在 restore marker 或维护 gate 时 fail-closed。
- **不对既有业务库**自动 migrate / `pg_restore --clean` / drop。
- API 进程存活 **不等于** 全组件 ready。

## 常用命令（同一业务内核）

```text
agentforge ops status --json
agentforge release inspect --manifest release.manifest.json --json
agentforge install plan --target <owned-path> --manifest release.manifest.json --json
agentforge install initialize --target <owned-path> --json
agentforge gate status --json
agentforge gate resume --actor <ref> --acknowledge-risks --verified --json
agentforge backup plan --json
agentforge restore plan --source-snapshot <id> --target <empty> --database-url <dsn> --json
agentforge upgrade plan --to-version <v> --to-revision <rev> --verified-backup --side-by-side --json
agentforge rotate prepare --purpose api_token --secret-ref ref:api_v1 --json
agentforge ops drill --target <empty> --source-snapshot <id> --database-url <dsn> --json
```

参数始终是明确目标 / planHash / 授权开关；**不提供**任意 SQL 或命令上传接口。

## 安装

1. `install plan` 诊断 Python/磁盘/路径；中文与空格路径应可诊断。
2. `install initialize` 生成 installation/deployment，gate 初始 **blocked**。
3. 数据库创建与迁移是**单独授权**步骤，不由 `start` 自动执行。

## 升级

1. 维护锁 → gate/drain → 全覆盖 drain → **已验证**升级前备份。
2. side-by-side 新 release，短期 migrator 角色；禁止原位 pip、禁止 stamp head。
3. 禁派发烟测后 **显式 resume**。失败：tested 兼容回退或完整备份恢复到隔离目标。

## 备份 / 恢复

1. `backup plan` 默认不 dump；`--authorize-dump` 才允许规划 dump。
2. 恢复默认新空 DB/state/端口；先持久 blocked / restore marker。
3. `ops drill` 默认禁派发；外部产品/费用联调另授权。`exit=0` ≠ 演练通过。

## 密钥

- 轮换计划不嵌入秘密原值；拒拷贝产品 HOME。
- 失败不回滚到已泄露 key；密钥遗失标记 irrecoverable，无万能后门。

## 支持矩阵（摘要）

| 组合 | 状态 |
| --- | --- |
| Windows native + Python 3.13 + 显式测试库 | 工程实现中；需环境证据 |
| 中文/空格 state 路径 | 有探测 helper；需实测记录 |
| 非管理员、无全局 PATH 修改 | 设计要求；默认路径遵守 |
| 真实双产品 T0 恢复联调 | **未在本批宣称完成** |
