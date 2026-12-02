# T0 缺口表：Claude Code + DeepSeek Harness

日期：2026-11-14（Asia/Shanghai）  
依据：[2026-11-14-goal-alignment-audit.md](./2026-11-14-goal-alignment-audit.md) §5.1；设计 01 §3～5、05 §7 M0。  
范围：正式 T0 候选改为 **Claude Code**（`claude_code_agent`）+ **DeepSeek Harness**（`deepseek_harness_agent`）。WorkBuddy 保留在 registry，但因桌面票证无 agent `submitTask`，**不作为本轮 T0 执行者**。

本表只记录可验证事实与缺口；不把单元测试通过等同于正式双产品任务完成。

## 0 总览

| 项 | Claude Code | DeepSeek Harness | 联合 T0 |
| --- | --- | --- | --- |
| 产品 / adapter | `claude_code` / `claude_code_agent` 0.1.0 | `deepseek_harness` / `deepseek_harness_agent` 0.1.0 | 两真实产品候选已注册 |
| 本机驱动面 | `claude -p --output-format json` | 隔离 `DSH_HOME` + `dsh --profile headless --json` | 可并列驱动，未经正式端点联跑 |
| access_level | `limited_auto` | `limited_auto` | **非** `controlled_auto`（双方 `approvalRoundtrip=unsupported`） |
| 本机鉴权（只读探测） | `authenticated`（`claude auth status` → oauth_token） | 进程注入有效 `DEEPSEEK_API_KEY`（`sk-`）后 `authenticated`；适配器级 create+submit 冒烟已过（2026-11-14） | 密钥勿写入仓库/聊天；正式端点联跑仍缺 |
| 正式端点双产品软件任务 | 全链已过（缩限） | 全链已过（缩限） | **同 run 全链已过**（无原生审批）；证据 `.agentforge/t0/full_chain_evidence.json` |

缩限声明（本轮诚实边界）：

- 不宣称原生批准/拒绝往返已接通。
- 不启用 Claude `bypassPermissions`；默认 `dontAsk` + `permission-prompts none`（需工具批准的动作可能被拒）。
- DSH 拒绝使用用户共享 `~/.dsh` 作为自动化家目录。
- 不把 WorkBuddy wbipc 插件管道（`http.fetch` / `subscription.check` / `authorize`）计为 agent 协作面。

## 1 缺口矩阵

状态约定：`ok` 已有代码+本机只读/mock 证据；`partial` 有实现但证据不足或受限；`gap` 阻塞 T0；`n/a` 本轮缩限不要求。

| # | 验证项 | Claude Code | DeepSeek Harness | 联合/平台 | 可执行验证 | 证据 / 缺口 |
| --- | --- | --- | --- | --- | --- | --- |
| T0-01 | 产品身份与版本可发现 | ok | ok | ok | `discover(windows_native)` | 本机 Claude `2.1.325`；DSH 桌面+bundled `dsh` 路径可解析 |
| T0-02 | 安装/CLI 可 inspect | ok | partial | — | `inspect(locationRef)` | Claude `--version` ok；DSH 依赖安装树/`dsh --help` |
| T0-03 | 鉴权可探测且不泄露秘密 | ok | ok（适配器级） | partial | `probe_authentication` + 隔离 home 冒烟 | Claude oauth 已登录；DSH 有效 `sk-` key 注入后 probe=authenticated，create 无 AUTH、submit 返回 `OK`；**未写入仓库**；正式 `create_profile` 联跑未证 |
| T0-04 | 能力矩阵诚实（无假 supported） | ok | ok | ok | `validate_capabilities` | 双方 create/submit/workspace/stop/inspect/close = supported；approvalRoundtrip = unsupported |
| T0-05 | 独立工作区绑定 | ok | ok | partial | `create_session` + `workspaceRoot` | 适配器层绑定 cwd；**平台实例账本联跑未证** |
| T0-06 | 独立会话创建/绑定 | ok | ok | ok | create_session → 正式 instance/session 记录 | 全链证据：正式 create_session 已跑 |
| T0-07 | 任务提交 | ok | ok | ok | `submit_task` / 正式 execution | 全链：adapter submit 后改码 |
| T0-08 | 事件可读 | partial | partial | partial | poll_events / ingest | 适配器事件可读；平台 event_ingestor 深度联跑仍弱 |
| T0-09 | 平台消息边界 | partial | n/a | partial | deliver_message | Claude message→submit；DSH message=unsupported |
| T0-10 | 原生批准/拒绝往返 | gap / 缩限 | gap / 缩限 | gap / 缩限 | respond_approval | 双方 unsupported；本轮诚实缩限 |
| T0-11 | 停止与子执行核查 | ok | ok | ok | request_stop + inspect_execution | 全链：adapter stop+inspect + 平台 stop/freeze 候选 |
| T0-12 | 恢复/交接 | gap | gap | gap | resume_or_handoff | 双方 unsupported（Claude 仅 submit 时 `--resume`） |
| T0-13 | 安全边界：不附私人会话、不读 secret | ok | ok | ok | 代码审阅 + 探测输出 | 无 ticket/key 入日志；DSH 拒共享 home；Claude 不默认 bypass |
| T0-14 | 角色能力匹配目标任务 | ok | ok | ok | 选小型双角色任务预检 | alpha/add.py + beta/mul.py；host_authorized pytest |
| T0-15 | 正式端点端到端（建议→分配→确认→双产品→停止→候选→审核→返工→集成→接受） | ok（缩限） | ok（缩限） | **ok（缩限）** | 隔离库+服务后按 audit §5.4 | **全链已过**：stop/freeze→needs_revision→rework→approve/release→integrate→host pytest→accept=`completed`（`.agentforge/t0/full_chain_evidence.json`）。原生审批缩限；业务库未动 |
| T0-16 | 一次中断恢复 | gap / 缩限 | gap / 缩限 | partial | 运行中停/恢复 | 平台 recovery normalize 映射 `unsupported`；产品 resumeOrHandoff 仍 unsupported（见 `test_t0_16_recovery_honesty`）；不伪造成功 |
| T0-17 | 固定候选 + 独立审核发现缺陷一次 | — | — | ok（用户审核） | stages/artifacts + 真实审核者 | 全链：用户 needs_revision 一次 + rework + approve/release |
| T0-18 | Runner/渲染隔离（A02） | — | — | partial | 固定 digest Runner | 默认 profile 已诚实 `blocked`；显式 host-authorized 可跑；**pinned Runner 仍 gap** |

## 2 产品能力快照（本机 2026-11-14）

### Claude Code

| 能力 | 状态 |
| --- | --- |
| createSession / submitTask / workspaceBinding / stopConfirmation / inspectExecution / close | supported |
| events / message | supported（message 映射为再一次 print） |
| approval / approvalRoundtrip / resumeOrHandoff | unsupported |
| 驱动 | `claude_print_json`；`permissionModeDefault=dontAsk`；`bypassPermissions=false` |
| 凭据 | `ANTHROPIC_API_KEY` 或 `claude auth login`；本机 oauth_token 已登录 |

### DeepSeek Harness

| 能力 | 状态 |
| --- | --- |
| createSession / submitTask / events / workspaceBinding / stopConfirmation / inspectExecution / close / requestStop | supported |
| message / approval / approvalRoundtrip / resumeOrHandoff | unsupported |
| 驱动 | `headless_json`；强制隔离 `DSH_HOME`；拒绝 `~/.dsh` |
| 凭据 | 需进程环境 `DEEPSEEK_API_KEY`（`sk-`）；适配器级冒烟已用有效 key 验证；共享 `~/.dsh` 仍不绑定 |

### WorkBuddy（非 T0）

wbipc 握手与 `broker/ListPipes|GetPipe` 已证；票证管道仅 `http.fetch` / `subscription.check` / `authorize`。`submitTask=unsupported`。保留 registry，不计入本轮双产品执行者。

## 3 阻塞项（按优先级）

1. ~~**DSH 自动化凭据**~~：用户环境 `DEEPSEEK_API_KEY` 已注入；适配器与正式 profile 均为 authenticated。
2. ~~**隔离运行环境**~~：`agentforge_t0` 已迁到 head；API 8766 健康；业务库未 stamp。
3. ~~**锁定小型软件任务说明书**~~：alpha/add.py + beta/mul.py；host_authorized pytest；无原生审批缩限。
4. ~~**适配器→平台联跑（会话/任务）**~~：全链已证（见 T0-15）。
5. **原生审批**：本轮缩限；不可把 `dontAsk` 伪造成 approvalRoundtrip。
6. **中断恢复 / resumeOrHandoff**：产品面仍 unsupported；平台侧诚实映射已锁定（Batch D）。
7. **Pinned Runner 渲染**：A02 已诚实 blocked；完整固定 digest 仍缺。

## 4 建议验证顺序（仍不改业务库）

1. 提供 DSH key 后：隔离临时目录下适配器级 `create_session` + `submit_task` 冒烟（各产品一次），保存去敏 transcript。
2. 授权隔离 PG + 服务组合后：单产品经正式入口跑通准备→会话→任务→停止核查。
3. 双产品最小任务：只读建议→用户分配确认→两产品各自改同一仓库不同路径→停止→固定候选→（人工或第二产品）指出一处缺陷→返工→同版本检查清单。
4. 将本表对应行从 `gap`/`partial` 更新为附证据链接；与「模块单测 done」分列。

## 5 本轮操作

初版仅新增本缺口表。同日后续：隔离库全链跑通并写入 `.agentforge/t0/full_chain_evidence.json`；A02/A04/A05 代码纠偏已落地。未改业务库、未提交、未宣称原生审批接通。
