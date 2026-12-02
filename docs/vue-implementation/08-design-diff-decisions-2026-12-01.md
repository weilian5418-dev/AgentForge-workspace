# 设计差异决策表（阶段 A）

日期：2026-12-01。依据：[07-visual-repair-plan-2026-12-01.md](07-visual-repair-plan-2026-12-01.md)。  
目的：把生成式 PNG 与工程契约之间的争议写成**可执行例外**，避免实施时暗中改规范掩盖偏差，也避免把原图波动全部算作实现错误。

对照截图目录：`output/frontend-repair-plan/2026-12-01/`（审查证据，非通过证明）。  
主参考图目录：`output/imagegen/lavender-suite/`。

状态说明：`已决议` = 契约已同步；`待校准` = 目标已定、像素值在后续阶段用叠图微调。

---

## 决策总表

| ID | 争议点 | 决议 | 原因 | 影响页面 | 目标截图 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| D01 | 管理页共享外壳宽度 | 全站管理侧栏统一 **296px**；原图 272–323 波动记为归一例外，不算实现错误 | 工程契约已归一；各页原图不一致 | 01、05–09、11、12 及所有 management shell | `01-overview.png`；审查 `overview-2048.png` | 已决议 |
| D02 | 新建任务外壳变体 | 合法 shell = **`taskManage`**（管理栏 + 任务栏）。router / manifest / 配方 / 契约必须一致；禁止再写「新建任务 shell=task」 | 原图双侧栏；实现已用 `taskManage` | 02 | `02-new-task.png`；`new-task-2048.png` | 已决议 |
| D03 | 新建页双侧栏宽度 | **不改**全局 296/314。`taskManage` 单独校准起点：**管理栏 ≈250px + 任务栏 ≈304px**（合计约 554，对齐原图量级）。最终值以叠图 ±2px 定稿 | 当前合计约 610，宽于原图；改全局会牵动全部管理页 | 02 | `02-new-task.png`；`new-task-2048.png` | 待校准 |
| D04 | 新建目标 textarea 高度 | 基准密度目标 **min-height 112px**（约 4 行正文），允许 96–120 内叠图微调。**废除**「先写 144 再用末尾 CSS 强压」 | 配方 144 与原图/当前紧凑版冲突 | 02；契约 Textarea 行 | `02-new-task.png`；`new-task-2048.png` | 已决议 |
| D05 | 首页快速入口层级 | 保留完整提示词模板能力。结构改为：**输入框外三块主入口** + **「更多模板」**展开其余项；禁止仅用框内四颗完整长文案芯片充当唯一入口 | 原图框外三入口；现实现框内四模板 | 01 | `01-overview.png`；`overview-2048.png` / `overview-390.png` | 已决议 |
| D06 | 收件箱主图 / alt | **主验收只用** `06-inbox.png`。`06-inbox-alt.png` 仅备选参考，**禁止**混拼两套布局或双基线 | 存在两张互不一致的生成图 | 06 | `06-inbox.png` | 已决议 |
| D07 | 图标与字体资产 | 自有标记复用 `BrandMark`；第三方 Harness 用正式本地资产，缺则中性字母块并记入差异报告；字体统一本地 AF Sans / AF Latin / AF Mono | 原图无完整工程字体与矢量包 | 全站 | 任意基准页字体检查 | 已决议 |
| D08 | 执行会话列与右工作面 | 保持契约：**TaskSidebar 314 + Conversation 602 → 右工作面起点 x=916** | 03 为共享外壳主基准 | 03、及依赖任务外壳页 | `03-execution.png`；`execution-2048.png` | 已决议 |
| D09 | Header 高度（桌面 / 移动） | 桌面 **72**；移动（&lt;768）**56**。实现与契约必须同值，禁止 56/64 长期并存 | 原契约 56；实现曾出现 64 | Header 全站 | 2048 Header；`overview-390.png` | 待校准（实现阶段 C） |
| D10 | 过时报告来源 | 不得再用：① `visual/report/design-diff-status.json` 中「设计图缺失」；② `visual/current` 中 2025-11-20 旧截图解释「当前代码」。新跑次写入 `visual/<repair-run>/` | 原图已在；旧 current 与现页不符 | 验收/CI/人工评审 | 新 `environment.json` + current | 已决议 |
| D11 | 交付页分栏 | 保持已修正方向：`minmax(340px, .52fr) minmax(0, 1fr)`；继续按列宽校准。**禁止**按旧「3fr/2fr 反转」诊断重做 | 旧报告已过时 | 04 | `04-delivery-review.png`；`delivery-2048.png` | 已决议 |
| D12 | 消息字号叙事 | 消息正文已是 **18/28**；不得再写「全站消息仍 15/22」。偏小集中在任务列表、计划、元信息、局部工具栏 | 避免重复错误工单 | 03、列表类页 | `execution-2048.png` | 已决议 |

---

## Shell 变体一览（与实现对齐）

| `meta.shell` | 组成 | 使用页面 |
| --- | --- | --- |
| `management` | Header + ManagementSidebar(296) | 01、05–09、11、12 |
| `task` | Header + TaskSidebar(314) | 04 |
| `taskManage` | Header + ManagementSidebar + TaskSidebar（双侧栏；宽度见 D03） | 02 |
| `execution` | Header + TaskSidebar(314) + 会话(602) + 右工作面 | 03 |
| `knowledgeDetail` | Header + ManagementSidebar(296) + KnowledgeTree | 10 |

页面正文**不得**覆盖 GlobalHeader 尺寸，也不得为单页改写全部 Sidebar 的全局宽度 token（`taskManage` 用独立 token / data-shell 作用域）。

---

## 报告与证据规则（阶段 A 固化）

1. 设计还原对照：`output/imagegen/lavender-suite/<page>.png` ↔ 当次 `visual/<repair-run>/current/...`。
2. 审查用预览截图：`output/frontend-repair-plan/2026-12-01/` 只作方案证据，不作通过证明。
3. 实施回归 baseline：仅人工确认后的浏览器截图；禁止首次自动截图升级为已批准基线。
4. 共享 token / Header / Sidebar / Button / 字体变更 → 必须重截全部 12 页。

---

## 阶段 A 退出检查

- [x] 本决策表覆盖修复方案 §3 全部争议点  
- [x] `01-visual-contract` / `03-page-recipes` / `05-visual-acceptance` / 双份 `page-manifest` 与 router 的 `taskManage` 一致  
- [x] 无「新建任务 shell=task」与「textarea 必 144」互相打架的主规格  
- [ ] 像素级双侧栏与移动 Header 高度：留给阶段 B/C 叠图定稿（D03、D09）
