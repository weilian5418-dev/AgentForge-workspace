# 受控执行与恢复入口

2026-11-21。以下是已接通的代码入口与前置条件，不代表已完成生产环境验收。

## 容器 Runner

通过现有 Runner ticket API 使用 `profileId=run_in_container`。参数示例：

```json
{
  "image": "registry.example/checker@sha256:<64位十六进制摘要>",
  "command": ["/usr/local/bin/check", "--workspace", "/workspace"],
  "timeoutSeconds": 120,
  "maxOutputBytes": 65536
}
```

镜像必须提前由操作者准备在本地；执行参数包含 `--pull=never`。Docker daemon 不可用时返回 blocked，不回退宿主执行。执行限制包括关闭网络、只读容器根目录、清除 capabilities、禁止提权、限制 PID/内存/CPU、非 root 用户及 `/workspace` 唯一工作区挂载。宿主路径包含逗号时拒绝挂载，避免 Docker mount 参数歧义。

输出写入临时文件并定期检查大小。超时或超限时对唯一命名容器执行 `docker rm --force`。清理未确认时返回 unknown，Runner 保留 needs_reconciliation；Docker 任务不使用宿主同步执行收据生成停止证明。

## 受控 worker

启动需要已配置的数据库、现有 schema 和相应数据库角色。下面的命令会执行实际工作，只在准备好允许处理队列任务时运行：

```powershell
agentforge components start queue-worker --json
agentforge components start graph-driver --json
agentforge components status --json
```

graph-driver 要求 `agentforge_driver` 控制角色；它消费 control/driver 队列，并持续执行 sweep 与 outbox 派发。queue-worker 消费普通队列。启动不会自动建库或迁移。

启动结果先报告 starting。worker 在 PostgreSQL 注册后记录 workerId、OS 进程创建身份和心跳；状态探测要求身份吻合、running 状态且心跳在 15 秒内。API、同步 Runner 与控制 worker 的承载关系会显示在状态 detail 中。

`components status --json` 的 workerIdentities 包含停止所需身份：

```powershell
agentforge components stop queue-worker --registration-id <registrationId> --process-key <processKey> --json
```

停止文件绑定本次注册 ID 与进程创建身份。worker 停止接收工作并等待运行中的任务、维护线程退出。CLI 等待窗口结束仍未退出时返回 stopRequested=true/stopped=false；它不会通过进程名或裸 PID 杀进程。进程退出本身也不代表全部业务副作用已经排空，仍需单独核对 drain report。

## 数据库恢复

默认保持仅规划。先创建空目标数据库与独立 state_dir：

```powershell
agentforge restore plan --source-snapshot <snapshotId> --target <isolatedStateDir> --database-url <targetUrl> --authorize-restore --empty-database-attested --output restore-plan.json --json
```

planHash 与目标 fingerprint 绑定数据库主机、端口和名称。URL 不允许查询参数覆盖 host/port/dbname/service/options；编码后的业务数据库名称也会被拒绝。准备计划不会自动连接数据库。

从计划文件预检（不执行恢复）：

```powershell
agentforge restore database --plan-file restore-plan.json --archive <backup.dump> --plan-hash <planHash> --authorize-restore --json
```

实际执行时从环境变量读取目标连接串，避免连接密码出现在恢复命令的 argv 中：

```powershell
$env:AGENTFORGE_RESTORE_DATABASE_URL = '<isolatedTargetUrl>'
agentforge restore database --plan-file restore-plan.json --archive <backup.dump> --plan-hash <planHash> --authorize-restore --execute --json
```

代码会重新核对目标、查询实际空状态，并执行 pg_restore custom 格式、单事务、no-owner/no-acl/no-password、exit-on-error 导入，不使用 clean/drop。失败、超时和成功导入都保留 restore 门禁；成功状态为 awaiting_reconciliation，不能直接恢复业务调度。业务对象、恢复 epoch、秘密材料与旧任务还需独立核验。

归档只能来自可信备份。PGDMP 头与哈希检查用于完整性识别，不构成归档来源的信任证明。

## 尚未完成的边界

publish、GC、backup 缺少完整的跨进程写入排空证明，当前 full drain 继续返回 unknown。MCP stdio 缺少实际沙箱执行后端及生产 profile；MCP OAuth、固定文档渲染环境、外部产品审批/停止/恢复仍保留原有支持边界。上述入口的自动测试不能代替真实 Docker、PostgreSQL 与外部产品验收。

## Docker 真实验证记录

2026-11-21 使用 Docker Engine 29.9.2 和本地已有的 Python 3.12 镜像（按 RepoDigest 固定）验证了 Runner handler。首次真实执行发现 --mount 参数的裸 rw 字段不被 Docker 接受，已移除该字段，使用 bind mount 默认读写行为。

修复后正常工作区写入、exit=7 返回、超时清理、输出超限清理均通过；另确认 UID=1000、只读根目录、只有 lo 网卡、CapEff=0、NoNewPrivs=1，以及未继承 AGENTFORGE 环境变量。测试容器已清理，临时工作区已移除，未访问业务数据库或调用模型。

证据：[2026-11-21-docker-runner.json](D:/AgentForge/docs/validation/2026-11-21-docker-runner.json)。此次验证覆盖实际 Docker handler，不代替数据库 ticket/API 全链路验收。
