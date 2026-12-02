# AgentForge 后端功能缺口核查

日期：2026-11-21（Asia/Shanghai）  
范围：`D:/AgentForge` 当前工作区源码，包含既有未提交及未跟踪文件；同时核对 `D:/AgentFront/apps/workbench-vue/src/data/repositories/live.ts`。

## 结论与计数口径

初次核查确认 **至少 13 类后端能力尚未完整实现**。按用户可感知的功能分类统计，同一能力在多个适配器中的重复缺失只计一类；这是缺口下限，不是完整需求分母，因此不据此计算完成百分比。随后已修复消息端点与快照投影，并继续实现容器执行、受控 worker、排空查询与数据库恢复路径。下表已更新这些能力的代码状态；已接通代码不等于通过真实环境验收。

另外单列：

- 1 类可选内置执行者能力限制：模型桥的流式/异步调用。
- 4 类前端相关的接口能力缺口。这些是页面能力的配套需求，不自动视为现有版本必须交付的范围。
- 5 处直接影响前后端联调的问题，不能与上述功能类别直接相加。
- 4 组已有实现、但真实环境验收尚未收口的工作，不能称为全部未实现。

后端已有相当多实际实现：本轮静态计数为 **483 个 Python 源文件、151 处 router 路由装饰器**。后者不是去重后的全部 HTTP 端点数量。这些规模数字不代表功能完成度。

## 13 类明确的实现缺口

| 编号 | 能力 | 当前代码与影响 | 源码证据 |
| --- | --- | --- | --- |
| G01 | Cursor 自动执行 | 会话创建仍返回 unknown；提交任务、事件、消息等返回 unsupported。发现安装不等于能执行。 | [cursor_agent.py](D:/AgentForge/src/agentforge/adapters/cursor_agent.py:105) |
| G02 | 通用 CLI 执行器 | 通用 CLI 候选可以发现，但 create_session/submit_task 等仍是占位行为。不能因为发现 Codex/Aider 就称已接通；Claude 专用适配器另有实现。 | [cli_agent.py](D:/AgentForge/src/agentforge/adapters/cli_agent.py:105) |
| G03 | WorkBuddy 任务执行 | 已有 wbipc 握手、会话和产品发现，但桌面 ticket 暴露的管道没有 Agent submitTask；任务提交/事件等不支持。 | [workbuddy_agent.py](D:/AgentForge/src/agentforge/adapters/workbuddy_agent.py:309) |
| G04 | 外部产品原生审批往返 | Claude/DSH 的 respond_approval 明确返回 unsupported。平台审批账本与决定接口已实现，但不能将决定送回产品完成原生 approve/reject。 | [claude_code_agent.py](D:/AgentForge/src/agentforge/adapters/claude_code_agent.py:373)、[deepseek_harness_agent.py](D:/AgentForge/src/agentforge/adapters/deepseek_harness_agent.py:429) |
| G05 | 运行中的主动停止 | Claude/DSH 在运行中 request_stop 返回 unknown，要求等待进程退出。自然退出后的停止确认不能代替执行中取消。 | [claude_code_agent.py](D:/AgentForge/src/agentforge/adapters/claude_code_agent.py:388)、[deepseek_harness_agent.py](D:/AgentForge/src/agentforge/adapters/deepseek_harness_agent.py:444) |
| G06 | 外部产品中断恢复/交接 | Claude/DSH 的 resume_or_handoff 明确 unsupported。Claude 提交任务时的 --resume 处理不能等同于完整中断恢复。平台恢复状态机已有实现。 | [claude_code_agent.py](D:/AgentForge/src/agentforge/adapters/claude_code_agent.py:413)、[deepseek_harness_agent.py](D:/AgentForge/src/agentforge/adapters/deepseek_harness_agent.py:470) |
| G07 | 容器 Runner 执行 | 已接通 service claim → Docker handler。后续 Docker 恢复后修复了 --mount 的非法 rw 参数，真实执行通过正常写入、非零退出、超时清理及输出超限清理四种场景；确认非 root、只读根目录、无外部网卡、无 capabilities 及禁止提权。尚未验证业务数据库中的 ticket/API 全链路。 | [profiles.py](D:/AgentForge/src/agentforge/runner/profiles.py)、[service.py](D:/AgentForge/src/agentforge/runner/service.py)、[真实执行证据](D:/AgentForge/docs/validation/2026-11-21-docker-runner.json) |
| G08 | 固定环境的独立文档渲染 | 默认 linux 渲染 profile 仍是未固定的宿主回退，状态 blocked/unsupported；显式 host_authorized 可运行。缺少实际固定镜像及独立隔离渲染执行链。 | [render_profiles.py](D:/AgentForge/src/agentforge/document_artifacts/render_profiles.py:104)、[renderer.py](D:/AgentForge/src/agentforge/document_artifacts/renderer.py:119) |
| G09 | 完整本机服务生命周期管理 | 已增加 graph-driver/queue-worker 的受控子进程入口、DB worker 注册、进程身份/心跳探测、精确身份停止请求。graph-driver 持续执行 sweep 和 outbox 派发；Runner/adapter-host 按真实承载进程报告状态。停止等待超时保留 draining，不执行按 PID/名称强杀。仍需真实 PostgreSQL 运行验收与完整强停/部署集成。 | [managed_worker.py](D:/AgentForge/src/agentforge/runtime/managed_worker.py)、[supervisor.py](D:/AgentForge/src/agentforge/runtime/supervisor.py)、[health.py](D:/AgentForge/src/agentforge/runtime/health.py) |
| G10 | 完整维护排空核查 | 新增 model、MCP、builtin、render、graph、queue 的实际账本查询，覆盖未结算调用、未结束连接/步骤、租约、唤醒、outbox 和 Procrastinate job；查询失败使用 savepoint 隔离并保留 unknown。publish、GC、backup 的跨进程写入证明尚未接通，故全局排空仍不能宣称完成。 | [drain_providers.py](D:/AgentForge/src/agentforge/runtime/drain_providers.py) |
| G11 | MCP stdio 启动传输 | 有 ticket/profile 校验接口，但最终 _spawn_under_profile 固定抛出 EXECUTION_PROFILE_UNAVAILABLE，没有实际安全启动后端。HTTP MCP 另有实现。 | [stdio.py](D:/AgentForge/src/agentforge/tooling/transports/stdio.py:68) |
| G12 | MCP OAuth | OAuth 配置映射为 oauth_unsupported，授权判断固定返回 unsupported；静态 bearer 和本机无认证模式另有实现。 | [auth.py](D:/AgentForge/src/agentforge/tooling/auth.py:19) |
| G13 | 数据库归档实际恢复 | 新增显式 execute_restore 与 CLI database 子命令。执行时核对 planHash、目标 fingerprint、归档格式及数据库实际空状态，以单事务 pg_restore 导入；密码不进入 argv/日志，成功后仍须恢复隔离核验。默认仅计划；尚未对真实隔离数据库执行恢复验收。 | [restore.py](D:/AgentForge/src/agentforge/operations/restore.py)、[操作说明](D:/AgentForge/docs/operations/controlled-execution.md) |

上述有的能力受当前外部产品接口限制，有的属于后端尚未接线；不能通过把 unknown/unsupported 改成 supported 来关闭缺口。

## 可选能力限制与前端配套缺口

内置执行者的 GatewayChatModel 同步生成与工具绑定已有实现，但 `_stream`、`_astream`、`_agenerate` 均抛 NotImplementedError。它是默认关闭的可选模块，单独记录，不计入上述 13 类主要缺口。

证据：[model_bridge.py](D:/AgentForge/src/agentforge/builtin/model_bridge.py:148)。

结合当前前端与 API 路由，还缺少下列完整配套能力；是否属于本期交付范围应以产品要求为准：

| 前端能力 | 当前后端边界 |
| --- | --- |
| 知识库管理 | 有检索、source/slice 与文档预览接口，未发现完整知识库/知识文档 CRUD 生命周期接口。 |
| 执行器 profile 编辑 | 有创建/验证、列表和详情；未发现通用更新 profile 的 PATCH/PUT 接口。不能把模型 provider 的 PATCH 视为 Agent profile 编辑。 |
| 交互终端 | 有只读日志接口，未发现交互式 PTY/WebSocket 会话接口。 |
| 网站产物受控运行预览 | 有 Markdown 预览、PPTX 渲染及产物读取/导出；未发现网站启动、端口、生命周期与访问控制的预览服务接口。 |

## 5 处前后端联调问题

### I01：消息发送接口曾发生 NameError（已修复）

`api/instances.py:create_message` 曾使用 `idempotency_key`，但函数签名与局部作用域没有定义这个名称。现已将 `Idempotency-Key` 作为 FastAPI Header 参数注入，并保留 body 中已有幂等键的优先级。

证据：[instances.py](D:/AgentForge/src/agentforge/api/instances.py:175)。修复前用替身 engine/UoW 直接调用端点函数，曾确认输出：

```text
NameError name 'idempotency_key' is not defined
```

复现没有连接数据库或创建真实消息。前端简化 `{text, recipientRef}` 能通过 MessageCreateRequest 校验；修复后本轮相关 Ruff、mypy 和协作/契约测试通过。

### I02：任务详情投影仍为空（已补齐主要聚合字段）

后端 RunSnapshot 声明了 files/messages/approval/code/changeTotals，查询投影过去只填了头部、roles、dependencies 等字段。现已在同一只读事务中加入消息列表、最新审批摘要和当前集成版本候选文件投影；代码文本与行级增删统计仍保持空/零，直到有对应的不可变 diff 报告。

前端 `loadTask` 现已消费这些后端字段；空结果仍代表后端没有对应的已确认事实。

证据：[snapshot 构造](D:/AgentForge/src/agentforge/queries/snapshots.py:395)、[字段默认值](D:/AgentForge/src/agentforge/contracts/snapshots.py:228)、[前端映射](D:/AgentFront/apps/workbench-vue/src/data/repositories/live.ts:145)。

### I03：审批详情未被前端消费（已修复前端映射）

后端 ApprovalSummary 已提供 actionDigest、标题、命令、作用域等字段；前端 `loadInbox` 现已构造 `ApprovalViewModel` detail。目录、有效期等字段仍按后端实际可用元数据显示，不再用空的固定 detail 遮蔽审批事实。

证据：[ApprovalSummary](D:/AgentForge/src/agentforge/contracts/plans.py:348)、[前端 detail](D:/AgentFront/apps/workbench-vue/src/data/repositories/live.ts:193)。

### I04：工具列表字段不匹配（已补前端兼容映射）

后端 McpServerSummary 返回 serverId/displayName/transport/status 等；前端 `loadTools` 现已兼容这些规范字段，并仅在没有显式 connected 时将 `enabled` 作为连接可见状态。真实探测结果仍应来自 catalog/probe，不把配置启用误当作网络探测成功。

证据：[McpServerSummary](D:/AgentForge/src/agentforge/contracts/tools.py:103)、[前端工具映射](D:/AgentFront/apps/workbench-vue/src/data/repositories/live.ts:248)。

### I05：任务状态映射不完整（已补齐前端规范状态）

前端 `mapRunStatus` 现已覆盖 preparing/planning/queued/awaiting_confirmation/awaiting_acceptance/blocked/canceled 等后端状态；保留后端权威枚举，不通过修改状态字符串掩盖消费问题。

证据：[前端状态映射](D:/AgentFront/apps/workbench-vue/src/data/repositories/live.ts:14)。

## 已有实现但尚未收口的真实验收

以下 4 组来自现有发布报告与本轮代码核对。报告中的历史执行不等于本轮重新验证：

1. 固定候选上的完整双产品协作，含原生审批、独立审核、中断恢复；已有缩限双产品交付记录。
2. F/QF 完整故障矩阵真实注入与恢复，已有机制层测试和部分探测。
3. 实际空目标数据库恢复及 RPO/RTO 测量，已有恢复计划与演练结构；还受 G13 实现缺口影响。
4. 真实 Agent 容量/效果 GoalSet，已有小窗口控制平面样本，不能代替完整目标实测。

参考：[D20 发布准入报告](D:/AgentForge/docs/acceptance/D20_发布准入报告_2026-11-15.md)。本轮没有查询当前业务数据库版本，不能用 11 月 15 日旧观察断言当前数据库仍落后；11 月 16 日用户流程报告已经记录过 0030 的就绪服务。

## 本轮验证

- 初始 `ruff check src --output-format concise`：**48 条诊断**，其中 `instances.py` 有 2 条同一未定义变量诊断。修复涉及文件后，`instances.py`、`snapshots.py`、`messages.py` 定向 Ruff/mypy 通过；全仓其余诊断多为导入、未使用变量及 Typer 默认参数规则，不能把它们都说成功能缺失。
- 定向 pytest：**60 passed、1 skipped、1 failed**，覆盖 API 契约、D03 adapter、D05 Runner、T0 恢复限制、D16 C、D19 A、D20 状态。
- 失败为 `test_registry_lists_candidates`：测试期望 5 个 adapter，实际注册表还包含 builtin_agent。属于当前测试预期与注册实现不一致。
- 修复前用数据库替身复现消息端点 NameError；修复后简化消息请求校验通过，相关协作/契约测试 **57 passed**。
- 前端 `pnpm typecheck` 通过，`pnpm test:unit` **4 passed**。
- 没有运行全量集成测试、真实产品任务、模型请求或数据库迁移。
- 后续已按用户要求修改实现并补回归测试，业务数据库未修改。后续验证记录见下节。

## 继续实现记录

- 容器、恢复、排空和受控 worker 的定向回归测试通过；最终检查结果以当前对话交付说明为准。
- 新增 SQLite 实际查询测试验证未结算模型调用与 unknown 渲染任务不会被误判为空；Docker、pg_restore 与 Procrastinate worker 使用受控替身验证执行分支，不作为真实部署证据。
- 服务身份检查区分“已退出/已替换”和“无法验证”，缺失或损坏的登记文件本身不能证明进程已经退出。
- outbox 派发器在空批次和异常时也释放数据库引擎，避免长期调度循环持续积累连接池。
- 修复 Windows 维护锁使用 os.kill(pid, 0) 导致控制台中断的问题；采用原生进程探测与 OS 文件锁，PostgreSQL advisory key 改用跨进程稳定的 SHA-256 派生值。
- 最终相关 pytest：**143 passed、1 skipped**；跳过项为当前 Windows 主机不允许创建符号链接的原有路径测试。
- 修改的 16 个后端源文件通过 mypy，18 个源码/测试文件通过 Ruff 与格式检查；compileall、git diff --check 通过。
- 前一轮环境探测曾发现 Docker Desktop Linux daemon 管道不可用、PATH 中未找到 pg_restore。用户要求重试后，Docker Engine 29.9.2 已可用，并完成四项真实容器场景验证；实际数据库导入尚未执行。
- 没有启动真实生产 worker，没有运行付费 Agent/模型，没有迁移或恢复业务数据库。

## 建议修复顺序

1. I01～I05 的首轮联调问题已修复；继续用真实隔离数据库验证快照中的消息、审批和文件投影。
2. 补服务生命周期与排空探测（G09/G10），避免 API 存活却不能证明完整服务可工作的情况。
3. 补真实执行核心能力：优先已可执行的 Claude/DSH 审批、停止、恢复，以及容器/固定渲染边界。
4. 根据产品范围补知识管理、profile 编辑、终端与网站预览，逐项做正式接口验收。
5. MCP stdio/OAuth、其他产品适配及实际恢复按照支持范围推进；真实联调完成后再更新支持声明与发布证据。
