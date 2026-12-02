# AgentForge 已实现代码与 v1.4 目标对齐审核

日期：2026-11-14（Asia/Shanghai）
仓库：D:/AgentForge。HEAD：6d71342。检查范围包含已提交D01～D12及当前未提交/未跟踪D13、D14相关代码，不把HEAD单独当作此次完整实现快照。

## 结论

总体领域分层仍符合v1.4：Python控制平面、PostgreSQL/outbox、LangGraph平台协作、用户确认与分配、实例和消息、阶段门禁、固定候选、同一集成版本验收均有对应实现。没有发现把完整外部Agent目标重新整体替换成平台内LangChain/DeepAgents循环的证据；目前仅见checkpointer使用langchain_core类型。

但实施优先级已经偏离“先证明真实跨产品协作，再扩展覆盖”的路线：正式注册的两个产品适配器仍不能执行真实会话，却已推进到文档渲染和检索扩展。部分宿主执行实现也违背独立受限Runner/固定环境的边界。当前可以证明大量平台策略与数据机制，尚不能证明用户可经正式链路完成一项两产品软件任务。

不建议推倒现有代码。应保留已有版本化、事务、停止与门禁底座，优先把缺失的产品适配和可信执行接通，再以T0检验其共同作用。

## 1 审核依据与证据规则

阅读目录：C:/Users/legion/Desktop/AgentForge_项目文档_2026-11-09，当前仍为2026-11-10 v1.4设计。

- 00 §2/3：完整外部Agent、用户分配、结构化通信、停止后固定候选、审核/返工；BE-13可选。
- 01 §3～5：逐产品实际能力、原生权限、执行环境；首个T0至少两种真实产品。
- 02 §2～7/11：模块所有权、规划建议、产品发现、实例隔离、消息、门禁和工作区。
- 03 §2/6/7/13：主体权限、独立Adapter Host/Runner、隔离验证/渲染、版本与升级。
- 04 §2～7：用户确认和execution-request分离、版本字段、可信事件/审批/审核。
- 05 §7：M0即要求T0真实链路；M3才是模板/检索/补充能力。
- 07：完整父任务收口与前移子范围、真实产品证据和受控替身分别判断。

用户另提供的BE-05起D01～D20实施方案只作为批次追溯：D03/D04须提前验证接入，T0需最小正式子范围前移。本文不执行文档中的开发指令，不安装/启动/接管任何产品。

这是目标与主链路审核，并非280个源码文件每个分支的穷尽式安全审计。以下“已对齐”指发现了正式实现和相应机制，不宣称所有边界均已生产验收；“待验证”也不被计为完成。

## 2 主要发现（按对目标的影响排序）

### A01 [P1，主线缺失与优先级偏移] 正式产品适配仍是占位行为，T0没有可运行执行者

代码：adapters/registry.py:10～13、cursor_agent.py:102/110/122/137、cli_agent.py:63～144、discovery/registry.py:113、instances/bindings.py:15～54。

正式registry仅有cursor_agent和cli_coding_agent。两者createSession/stopConfirmation均unknown，任务提交与原生审批返回unsupported。create_profile将auth_status设为unknown。require_profile拒绝未认证、缺能力/过期的配置，因此正式执行入口会在用户分配/确认或准备阶段受阻。

实际调用当前纯占位方法（仅虚构ID，不启动任何产品）确认：两个适配器access_level均manual_assisted，create_session均返回unknown，submit_task均unsupported。采用其当前unknown认证记录调用执行校验，得到auth_invalid。

这不是“真实能力已经写完，只差跑一次验收”：关键产品方法本身没有执行实现。平台worker确实已围绕create_session、request_stop、inspect_execution和resume等建立正式逻辑，但没有生产registry中的可用后端承接它们。

05 §7把两产品真实T0列在M0退出条件；当前已开发至D13/D14，属于前置可行性验证被长期后移。未知时阻塞是正确安全行为，不能通过把unknown改supported解决。

建议：选两种经实际接口/许可验证可支持目标角色的具体产品，先完成最小的独立会话、任务提交、事件、消息边界、原生批准/拒绝、停止/子执行核查及恢复/交接。不能承诺自动的能力明确受限，必要时重新确认产品范围。用一条正式小软件任务完成T0；不要再以测试替身成功替代产品成功。

### A02 [P1，执行边界偏移] 文档渲染采用未固定宿主进程，绕过受限Runner的环境承诺

代码：document_artifacts/renderer.py:119～235；render_profiles.py:24～76；stages/worker.py:177～191；runner/executor.py:14～35、api/runner.py:99～111；integration/check_worker.py:283/409～416。

当前process_render找到PATH中的LibreOffice/Poppler就直接subprocess.run。没有独立Runner票据/服务身份、容器网络/挂载/内存/PID隔离、批准的镜像digest检查，且未提供经白名单构造的子进程env。默认profile名为renderer-linux-lo-poppler-v1，image_digest实际是sha256:unpinned-host-fallback，组件版本是host，字体hash来自声明列表而非实际环境探测。profile_status仅凭可执行文件存在就ready。

受控复现：替换探测为工具存在、替换subprocess.run为仅记录参数的拦截器。无任何Runner票据就尝试启动review-soffice，env参数缺失；profile_status返回ready及unpinned-host-fallback。没有实际执行LibreOffice、解析真实不可信文件或读取秘密。

03 §2/6/7及D05/D13要求平台控制的验证/渲染进入可信受限边界并固定环境。宿主软件安装存在不等于该环境已隔离或版本固定；同一profile hash也不能区分不同实际工具版本。

更广的运行边界仍未收口：Runner API在本进程直接调用execute_runner，后者执行Python profile；run_in_container始终blocked。集成检查构造containerVerified=False，执行器仅支持明确host_authorized。受限能力不足时阻塞是正确的，但意味着默认container策略的完整交付无法据现有实现验收。不能仅将函数命名Runner或内部加签等同于OS/服务权限隔离。

建议：将渲染及检查接入真实独立的受限Runner/执行服务，使用已验证digest与环境指纹；未满足时blocked。显式高风险宿主模式如需支持，应独立授权、明确限制，不伪装为默认Linux固定容器profile。此处不要求把所有外部Agent装进容器，外部原生执行与平台验证分别管理。

### A03 [P2，规划行为偏差] 规则模式只造单writer，team成为标签

代码：planning/proposals.py:175～241；planning/executor.py:28～53；contracts/runs.py:30～60。

build_rules_draft不使用任务耦合/并行特征做不同拆分；无论简单还是复杂目标，都生成role_writer、wp_deliver、stg_impl，requiredReviewRoles为空。run.mode=team时只把routing.mode写team，角色与工作包并未增加。无规划模型配置是公开允许的路径，auto会选此规则草稿。

合成复现：

| 请求 | routing | 实际角色/工作包 |
| --- | --- | --- |
| team，要求API和客户端独立开发及独立审核 | team | 一个writer、一个包、无review role |
| auto，单处拼写修改 | single | 同上 |
| auto，要求API与客户端并行及独立审核 | single | 同上 |

当前已有真实ModelGateway规划路径、用户修订与编译校验，所以不能说“系统完全没有规划能力”。问题在公开规则路径没有实现文档所述建议依据与任务结构，并可能对用户显示team而实际仍是单角色。

建议：把规则输出明确定位为需补齐的初稿，对无法满足的团队/审核要求返回needs_input或提示改用规划模型；或完成基于预检事实的拆分建议。编译时校验建议模式与角色/工作包/审核结构的一致性，保留用户最终决定，不强制每个任务都多人执行。

### A04 [P2，产品/环境建模偏差] WSL标签来自当前宿主扫描，CLI产品也被合并为泛化名称

代码：adapters/cli_agent.py:18～45、cursor_agent.py:27～55、discovery/service.py:49～70。

两个adapter接受environment='wsl'时仍运行当前宿主的shutil.which/Windows目录检查，然后把结果标成wsl；没有选择具体发行版或在其中核验安装/路径。通用CLI适配器还把claude/codex/aider登记为同一个productId=cli_coding_agent，版本unknown。

用替身PATH查找返回C:/review/codex.exe，分别discover(windows_native)和discover(wsl)，同一个Windows路径仅改变environmentId就出现两份发现结果。没有实际执行WSL或产品进程。

01/02要求产品、安装、配置及运行环境分别真实绑定；环境标签错误会污染后续能力/路径/授权证据。泛化适配器ID可以共享，但不能用它代替实际产品身份。

建议：未实现WSL探测前显式unsupported；实现后按发行版和运行身份扫描，保留环境原生路径与明确映射。将真实产品ID/版本从通用adapter类型中分离。不要把注册了两个adapter等同于两个真实产品已接入。

### A05 [P2，功能交付与收口偏差] 检索正式入口仍缺结果链路，底层单测不能代表D14完成

代码：api/retrieval.py:150～217；retrieval/worker.py:129～166；docs/reviews/2026-11-13-D14-acceptance.md。

当前search入口查询授权与ready generation后，仍无条件构造hits=[]；generation存在时status=ready，但coverage.reason_code=SEARCH_WORKER_REQUIRED、evidence_status=not_run，没有调用正式检索返回命中。context.pack_build/summary_build的异步worker仍返回unsupported_pack_worker并将accepted标failed。

底层已有真实rg、scope/ledger鉴权、slices、索引、同步pack等大量实现，不能据此称“没有检索”。但是用户通过正式搜索/持久交接路径仍无法得到与底层测试同等的功能。这是未完成联动，不应由“API已存在/队列intent已注册/单元done”代替。

旧D14验收表将多个项列done，同时边界段又承认完整联动未过；后续审核报告也已指出问题。建议统一区分implemented_module、integrated、real_environment_verified，保持整批未收口；优先T0后，再把搜索materialization、generation、结果与跨进程交接接成正式可复现路径。

## 3 没有偏离、值得保留的部分

| 目标 | 当前代码证据 | 判断与边界 |
| --- | --- | --- |
| 规划与执行分离，用户决定执行者 | planning/service.py的create/propose/revise/put_assignments/decision；instances/preparation.py | 分层正确；确认绑定版本并核对能力，不是创建run即开工 |
| 规划模型与外部Agent区分 | models/gateway.py、planning/executor.py、adapters/registry.py | 概念仍分离；没有把模型端点自动视为完整产品 |
| 产品会话和实例独立 | instances/context_loader.py、worker.py、session_coordinator.py、runtime/execution_context.py | 正式账本/范围绑定已建立，真实产品实现不足见A01 |
| 消息由平台传递，文本不能直接授权 | messaging/protocol.py/service.py/delivery.py、instances/event_ingestor.py | 类型化和来源边界已建立；不等于原生消息接口已可用 |
| 阶段停止、固定候选、可信验证、返工再放行 | stages/service.py/worker.py、runner/quiescence.py、artifacts/service.py | 核心机制符合目标；真实停止、渲染环境和产品审核仍须证明 |
| LangGraph只管理平台协作 | driver/graph.py/nodes.py、recovery/* | 确实有平台协作StateGraph，不是另写外部Agent内部工具循环 |
| 单一集成版本与manifest验收 | integration/*、delivery/manifest.py/acceptance.py | 选定来源、固定树、技术评估与用户接受分离；容器/原生审核能力缺口仍影响真实完成 |
| 未知或不支持不伪造成功 | adapters返回unknown/unsupported、require_profile拒绝、container要求不满足则阻塞 | 应保留；下一步应增加真实能力而不是放松门槛 |
| 后端/API/CLI范围 | api/*、cli/main.py | 没有平台前端不算偏离：00明确当前文档未增加界面任务 |
| PPTX、检索保留 | document_artifacts/*、retrieval/* | 属于原范围，开发它们本身合理；优先级与过早收口问题见A01/A05 |

模板D15、平台MCP D16、可选内置执行者D17及完整OPS尚待后续实现，按当前开发阶段列待开发，不因此认定设计跑偏。BE-13可选，未实现不能强行要求；MCP也不能代替完整产品适配。

## 4 当前“能证明什么”与“用户能跑什么”

本轮全量测试：611 passed、59 skipped，约114.02秒。Ruff lint通过；format为27文件待格式化、385通过；mypy检查280源文件，6个错误（retrieval/slice_store.py三处Any返回；stages/worker.py复用变量造成三处RenderOperation类型错误）。当前125份Schema/OpenAPI与内存重新生成结果全部一致。

这些测试覆盖大量平台规则、临时文件/Git、消息/审批/状态模拟，部分历史报告也记录过真实PG隔离机制测试。不能把全部测试笼统叫“全是mock”，也不能把611项通过等同于两产品真实协作。

本轮实际应用账号只读连接确认：

- 源码Alembic head与配置expected为20261113_0020。
- 本机业务数据库仍是20261111_0009，check_database返回unavailable（版本不匹配）。
- 旧agent_profiles/agent_instances/stages存在；artifact_candidates、driver_threads、delivery_manifests等后续关键表未部署。

这不是源码缺迁移的证明，也不是自动升级数据库的授权；它表明当前本机无法作为D05以后完整运行验收环境。独立隔离数据库结果与实际运行环境应分开记录。需要备份和授权的迁移/分权/启动验证，不应通过stamp或服务账号提权掩盖。

runtime/components.py对Driver/queue/Runner/Adapter Host仍静态报告not_implemented，CLI start(local)只启动API并提示缺少组件；队列工作器和领域worker代码已有，故该目录状态也应从实际可探测服务事实产生。单机监督启动与完整OPS还未验收，应列运行集成缺口，不把API health解释为产品可执行。

scripts/acceptance/d11_vertical_stub.py明确只是打印checklist。它保持了真实性，却不能作为正式T0驱动器/证据。D11故障矩阵和README也明确真实产品pending；本报告没有发现应将这些诚实限制改成成功的理由。

## 5 建议纠偏顺序

1. 建立基于当前提交的T0缺口表：两产品、版本、环境、接口、角色能力、工作区、停止、审批、消息、安全边界和恢复。每项指定可执行验证与证据，未知时缩限或换候选，不先宣传自动支持。
2. 优先落实A01及受限执行边界。保持原有协议/服务/账本，提供真实实现，不增加永久演示旁路。模型规划可以继续独立配置，外部产品原生联网不宣称全经ModelGateway。
3. 在授权的隔离环境迁移、分权并运行服务组合；修静态错误和运行状态探测。不要直接改现有业务库来凑通过。
4. 选一个小型软件任务跑正式端点/CLI：只读建议→用户分配与确认→至少两产品各自开发→停止核查→固定候选→独立审核发现一次缺陷→原角色返工→同版本集成测试→用户接受，并做一次原生批准/拒绝和一次中断恢复。
5. T0真实通过后，补规则规划、WSL发现、检索持久交接和文档固定渲染剩余范围。PPTX仍保留发布要求，不因优先级调整擅自删范围。
6. 后续每批同时给出模块完成度、正式链路完成度、真实环境证据和父任务状态。保持“代码问题整改关闭”与“整个BE/D/M里程碑完成”分离。

近期不建议继续扩大D15～D20的实现面来替代T0验证；这是优先级建议，不是自动暂停任何其他聊天或用户工作。

## 6 本轮操作与限制

仅新增本报告。没有修改业务代码/测试/文档基线、自动格式化、迁移数据库、安装外部产品、读取原生凭据、接管私人会话、发送模型请求、发消息给其他聊天或使用子Agent。

运行：全量pytest、Ruff lint/format、mypy、alembic heads、契约内存导出对照、本机数据库只读版本/表检查。

定向复现：规则草稿在team/简单auto/复杂auto下的结构；正式registry适配器无副作用方法和能力校验；PATH替身下Windows→WSL错误标注；renderer工具探测和子进程调用均拦截，仅在临时目录中构造合成输入。没有执行真实渲染器或外部Agent。临时目录已清理。

未执行：真实两产品T0、收费模型、Linux/WSL生产组合、完整迁移恢复、隔离队列容量或全部集成测试。59项默认跳过明确不计通过。结论基于当前代码/本轮验证，不把其他报告中的done当作已验收事实。

## 附录 A — 同日补记（A01 进展，不撤销正文结论）

补记时间：2026-11-14 下午（Asia/Shanghai）。后续同日已建隔离库并跑正式 CLI 冒烟；**未改业务库、未跑完整双产品软件任务**。

正文 A01 写「正式 registry 仅 cursor/cli 占位」——**就当时检查范围仍成立**。同日后续实现后，registry 已增加可驱动候选，正式 discover/profile 已写入隔离库，但 **T0 完整双产品任务链路仍未通过**，故 A01 的目标级判断继续有效。

| 适配器 | 相对 A01 的变化 | 仍不能宣称 |
| --- | --- | --- |
| `claude_code_agent` | 适配器冒烟 + 正式 profile=`limited_auto`/`authenticated` | 完整任务联跑、原生审批、controlled_auto |
| `deepseek_harness_agent` | 同上（用户环境 key + 隔离 home） | 完整任务联跑、原生审批 |
| `workbuddy_agent` | wbipc 握手可建 RPC 会话 | 无 agent submitTask → 不入 T0 执行者 |

详细缺口与验证项见同目录：[2026-11-14-T0-gap-claude-dsh.md](./2026-11-14-T0-gap-claude-dsh.md)。

### 附录 A.1 — 纠偏进度（相对 §5）

| §5 步骤 | 状态 |
| --- | --- |
| 1 T0 缺口表 | 已建 `2026-11-14-T0-gap-claude-dsh.md` |
| 2 A01 真实适配 | 两产品适配器级驱动已证；正式 CLI discover/profile 已写入隔离库 |
| 3 隔离库迁移与服务组合 | **已做**：库 `agentforge_t0`→`20261114_0021`；API `127.0.0.1:8766` health=ok；**未改业务库 `agentforge`** |
| 4 正式双产品小任务 | **同 run 全链已过**（缩限无原生审批）：create_session→submit→stop/freeze→needs_revision→rework→approve/release→select/integrate→host_authorized pytest→manifest→user accept=`completed`。证据 `.agentforge/t0/full_chain_evidence.json`。`run=run_1987a42d1ec14bd29b40`；`version=iver_5ecf411092c14b0a9190cc1cc06562b8`；validation 2 passed；nativeApproval=`unsupported` |
| 5～6 后置项 | A03/A04/A05/A02 同日纠偏见附录 A.2～A.5；完整 pinned Runner 仍 gap |

### 附录 A.2 — A03 纠偏（同日）

`build_rules_draft`（`rules-v2`）已对 `mode=team` 或 goal 明示双路径/双产品（如 `alpha/`+`beta/`、Claude+DeepSeek）生成两 writer + 两 WP + 互斥 writeScopes；单目标 auto 仍为单 writer。CLI：`run create --mode`、`run assign --binding role=profile`（可重复）。单元测试 `test_plan_proposals` 覆盖单/双/team。仍**无**独立 review role；独立审核要求仍靠用户修订或规划模型。

隔离配置在 gitignored `.agentforge/t0.env`；证据摘要 `.agentforge/t0/formal_smoke.json` / `same_run_dual_evidence.json` / `full_chain_evidence.json`。

### 附录 A.3 — A04 纠偏（同日）

未实现 WSL 发行版内探测前，`cursor`/`cli_coding_agent`/`claude_code` 对 `environment=wsl` 返回空列表，不再把宿主 PATH 结果标成 wsl。`cli_coding_agent` 发现结果按二进制分离 `productId`（`claude`/`codex`/`aider`），`adapterType:cli_coding_agent` 仅作适配器类型注记。

### 附录 A.4 — A05 纠偏（同日）

正式 `POST /api/v1/retrieval/search`：ready generation 存在时加载 materialization 并调用 `run_authorized_literal_search` / `search_paths` 返回 hits；无 generation → `INDEX_NOT_READY`；有 generation 无 materialization → `MATERIALIZATION_MISSING`。不再无条件 `hits=[]` + `SEARCH_WORKER_REQUIRED`。

`context.pack_build` / `context.summary_build` worker：完整 payload（已鉴权 candidates + scopes / packId）走正式 `build_context_pack` / extractive summary 并落库；缺字段仍诚实失败（不 silent accept）。证据 `.agentforge/t0/batch_d_evidence.json`。

### 附录 A.5 — A02 纠偏（同日，诚实收口）

默认 `renderer-linux-lo-poppler-v1`（`sha256:unpinned-host-fallback`）在宿主工具存在时状态为 **`blocked`**，不再 `ready`；`process_render` 拒绝未授权宿主回退（`renderer_environment_unpinned`）。显式 `renderer-host-authorized-v1` 可标 `host_authorized` 并允许宿主子进程。固定 digest 的独立 Runner **仍未实现**，完整父任务渲染验收仍 gap。

### 附录 A.6 — 仍开放项（相对正文建议，同日）

| 项 | 状态 |
| --- | --- |
| 原生批准/拒绝往返 | 产品 `unsupported`；本轮缩限，不伪造成功 |
| 中断恢复 / resumeOrHandoff | 平台 normalize/handoff 机制在；Claude/DSH 产品面 `unsupported`（T0-16 诚实锁定） |
| Pinned Runner 渲染/校验 | gap（需镜像 digest 与独立执行服务） |
| 业务库迁移 / 本机 OPS | 未授权；仅隔离库 `agentforge_t0` |
| D15～D20 | 见附录 A.7（2026-11-15）：工程已扩面；发布准入仍未通过 |

### 附录 A.7 — D19/D20 工程落地补记（2026-11-15，不撤销正文结论）

补记时间：2026-11-15。核对源码、收口记录与数据库观察后：

- **不宜再写「D19/D20 仅有方案」**：已有实现与单元测试（operations / `quality/` / Alembic `20261115_0030` / SCHEMA `1.16`）。
- **有实现与单测 ≠ 能力全部可用或验收通过**；完整业务验收、真实运行环境与发布准入**尚未结束**。
- 日常业务库 `agentforge` 仍约 `20261111_0009`（readiness unavailable）；隔离库 `agentforge_t0` 历史约 `20261114_0022`，均未宣称已跟到 `0030`。升级须备份+授权维护，禁止 stamp。
- 权威工程口径：[../acceptance/D20_发布准入报告_2026-11-15.md](../acceptance/D20_发布准入报告_2026-11-15.md)；CLI：`agentforge qa status`。
- 正文 §5「近期不建议继续扩大 D15～D20 替代 T0」作为**当时优先级建议**仍可理解；本附录记录扩面已发生，但**不**把扩面计为 T0/发布完成。
