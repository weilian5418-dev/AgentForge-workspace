
# AgentForge D13：Markdown 与 PPTX 产物适配——详细实现方案

日期：2026-11-13（Asia/Shanghai）。对应任务：BE-09；对应审核：R16 的产物部分。

本文是待实施设计，不是已完成功能说明。只生成仓库 Markdown，不修改业务代码、数据库、现有暂存区或桌面文件。代码依据为 `fa92e07` 加当前工作区 D11～D12 修复；工作区已有大量暂存修改，实施时必须保留，不能先 reset。迁移编号由实施时实际 head 决定。

承接：[D12 详细方案](D12_一致状态_SSE与最终验收_详细实现方案_2026-11-12.md)；参考：[D11～D12 修复记录](../reviews/2026-11-12-D11-D12-fixes.md)。这些记录不代替本批对实际版本、依赖和产品能力的验收。

推荐先读第 1～4 节和第 17 节的任务表，写某个模块时再读对应技术章节。Markdown 看第 7 节，PPTX 看第 8～10 节，持久任务和门禁联动看第 12～14 节。

## 1. D13 要解决什么

D06 已提供候选冻结、对象存储、基础验证和发布；D10 决定阶段是否放行；D12 决定固定交付版本的整体检查和用户验收。D13 要让“Markdown / PPTX”成为真正能生成、导入、检查、预览、返工和交付的产物类型。

例如，开发 Agent 提交 `docs/implementation.md` 和 `docs/architecture.pptx`：

1. 平台固定这两个文件、图片、来源引用和交付契约。
2. Markdown 检查必需章节、内部锚点、本地资源和引用映射。
3. PPTX 先检查包和关系，再渲染全部实际页面，检查备注、字体和可识别布局问题。
4. 确定性检查结果和独立语义/视觉审核分别保存。
5. 有问题时定向返工，修复生成新候选，旧报告不能放行新文件。
6. 最终 manifest 分别列出文档/演示文稿的对象、检查和审核，用户验收绑定准确版本。

本批不把 `.pptx` 改名成 `.pdf` 就算成功，也不靠“文件存在、能解压、进程 exit 0”判定交付通过。

### 1.1 范围

必须完成：Markdown AST 结构和引用验证；受限 PPTX ZIP/XML/关系检查；实际备注；中文、图片、表格样本；固定环境逐页渲染；有边界的布局检查；版本化报告和预览；D10/D12 联动。

D14 才做跨仓库索引、语法符号搜索和检索服务。D13 仅定义 SourceRef/ResourceRef 和固定来源回读，不提前做向量库或广播全量聊天。

平台主要协调外部完整 Agent。已有 Agent 可以生成内容；平台提供确定性适配器和受信验证器，不为了生成 Markdown/PPTX 重写外部 Agent 的内部模型/工具循环。

## 2. 当前代码哪些可用，哪些必须改

路径均相对于 `D:\AgentForge`。

| 当前文件/方法 | 复用内容 | D13 必须补充 |
| --- | --- | --- |
| `artifacts/validators.py::ValidatorRegistry` | 显式注册、查找实际验证器 | 从仅 ID 查找扩展为 ID+version；配置严格验证；结构化 finding 和 coverage |
| `artifacts/service.py::ArtifactService.verify` | 读取冻结对象、基础真实性检查 | 当前只传 contract/environment/candidate 元数据，没传验证器 config；重活移出事务，报告绑定 config/输入/环境/来源 |
| `contracts/artifacts.py::ArtifactContract / ValidatorSpec` | criteria、required、validator.version/config | 加有类型的 Markdown/PPTX 内容要求，明确适用检查和审核，不让客户端覆盖权威结果 |
| `contracts/artifact_bus.py` | freeze、verify、publication、report | 引入受信 ValidationOperation/Request；公开体只选择批准的 validator 配置引用 |
| `storage/models.py::ArtifactValidationReportRow` | 候选、版本、哈希和 evidence | 增 config_hash、input_bundle_hash、环境指纹、operation_ref、coverage/findings 对象引用 |
| `stages/worker.py::process_submission` | 停止后冻结并请求验证 | 当前已有候选就 continue 会漏验证续跑；冻结与检查拆开，所有必需操作都能幂等恢复 |
| `stages/service.py::_facts` | D10 根据报告组装事实 | 目前带 config 的历史报告会保守阻塞；正式按配置指纹匹配，聚合全部必需检查而非最后一个报告 |
| `planning/proposals.py` | 规则规划为产物分配验证器 | 统一真实 ID/version，例如 markdown_structure@1；无对应能力不能用 sha256 替代 |
| `integration/objects.py` | 固定内容寻址对象和树 | 参考其身份/哈希规则构造文档资源 bundle，不把文档 zip 当代码树权限 |
| `integration/checks.py / check_worker.py` | 持久操作、批准策略、环境与报告边界 | pytest 只适用于代码；文档最终检查按 kind 选择真实 validator profile |
| `delivery/manifest.py` | 不可变 manifest、成员证据和版本 | 当前偏向必需 code_tree/other_artifact；增加 markdown/pptx 成员及独立适用检查、审核集合 |
| `delivery/acceptance.py` | 同版本、成员检查、依赖闭包、用户决定 | 文档不因全局 pytest 失败被误判，也不能在 required 语义/视觉审核缺失时接受 |
| `environment/verify.py::artifact_probe` | 旧单页 PPTX/备注/渲染烟测 | 它使用 `-singlefile`，只证明一个样本；不能复用成全页质量验收 |

本次读取本机已安装版本：markdown-it-py 4.2.0、python-pptx 1.0.2、defusedxml 0.7.1、Pillow 13.0.0。它们是当前本机版本，不是网络最新版本；渲染依赖及字体须另外检查，不从“Python 包能导入”推导 LibreOffice/Poppler 已可生产使用。

## 3. 技术选择和不变量

| 层 | 选择 | 为什么这样写 |
| --- | --- | --- |
| Markdown 解析 | markdown-it-py 固定 preset/扩展，tokens → SyntaxTreeNode 或自有 AST DTO | 标题/链接/代码块不能只靠正则匹配 |
| PPTX 生成 | python-pptx + 受控模板/数据模型 | 生成对象可回读、备注可显式写入；不执行上传 Python 模板 |
| ZIP 读取 | Python 3.13 zipfile + 流式预算限制 | 先检查包再让高层库/渲染器读取 |
| XML | defusedxml、固定命名空间、禁 DTD/实体/外部取数 | 引用关系属于内容，不是执行许可 |
| 渲染 | 固定 digest 的受限 Linux renderer 镜像，LibreOffice → PDF → Poppler PNG | 字体/版本稳定；实际逐页证据可保存 |
| 图片/像素 | Pillow 有界读取、像素和格式检查 | 不信任扩展名、宽高声明或无限解码 |
| 状态 | 原有 PostgreSQL、outbox、D11 控制/恢复、D06 对象存储 | 不新建内存后台任务作为权威账本 |

核心不变量：

- 文件字节、资源包、检查定义/配置、来源范围和环境指纹全部固定，任何一个变化都使旧报告不适用。
- 源输入只读，生成目录、渲染输出、审核快照与交付对象分别绑定 ID。
- 结构有效、引用可达、支持主张、可渲染、视觉通过是不同事实。
- 缺依赖/缺字体/未联网/未审核必须显示 blocked、not_run 或 waiting，不能全部变成 passed。
- `python-pptx` 可以写 PPTX，但不承担实际版面渲染器职责；LibreOffice 成功不证明内容语义正确。
- 必需视觉/语义审核只能由有权限且绑定请求的审核者提供，不能由生成者自报。
- 工作区中的修复产生新候选；平台验证器不得在同一候选上悄悄补备注、换字体或修 XML。

## 4. 借鉴“深入 CC”，具体落在哪里

课程“深入 CC”是对源码的分析，内部符号不是本项目可调用的稳定产品 API。这里只借鉴机制，第三列是 AgentForge 的工程设计。

| 参考机制 | 要借鉴的代码原则 | D13 应用 |
| --- | --- | --- |
| s03 的 `PermissionResult`、validateInput、权限管线与执行前再检查 | 参数有效和允许执行分开；原生执行前复核最终参数 | Parse → ContractResolver → PolicyEvaluator → Runner；文件读、渲染、外链探测分别授权，不能把 renderer 可运行当作网络获准 |
| s13 的 `LocalShellTaskState`、输出文件、完成通知 | 慢任务持久化身份、结果与通知分开 | RenderOperation 先写账本，受信 worker 渲染；日志存对象，通知只带 operation/report/pageSet ID；不复制教学版内存字典 |
| s16 的教学 ProtocolState/dispatch_message/match_response，以及深入部分的结构化 mailbox schema/requestId | 响应绑定请求与合法响应者，协议与门禁分开 | 文档语义和逐页视觉审核绑定 request/candidate/bundle/render/config/assignment，消息里的“看过了”不直接放行 |
| s18 的会话 cwd 与独立子执行工作目录 | 实际执行目录必须是平台绑定 | 每个生成/渲染操作独立 scratch，显式 cwd，不调用全局 chdir，不把开发 worktree 当渲染目录 |

对应来源 S1～S4 见文末。后台化只能改善调度，不能让超时、授权、输入固定或报告真实性失去约束。

## 5. 文件和模块怎么组织

```text
src/agentforge/
  contracts/documents.py           # DocumentSpec、Bundle、Claim、Render/Review 契约
  document_artifacts/
    contracts.py                  # 当前批准 ArtifactContract → 类型化配置
    bundle.py                     # 固定入口文件/资源/来源清单及哈希
    sources.py                    # 有权限、哈希与范围的来源回读
    registry.py                   # kind → 生成/导入和验证 profile
    generation.py                 # 规则生成协调；外部 Agent 仍走 D09
    imports.py                    # 上传/已停止工作区 → 固定输入
    markdown_parser.py            # 有界 AST 与定位
    markdown_checks.py            # 章节、锚点、链接、来源映射
    markdown_preview.py           # 安全预览派生物
    pptx_package.py               # ZIP 预检和 OPC 包图
    pptx_checks.py                 # 实际页序、标题、备注、关系
    pptx_generation.py            # 受控 SlideDeckSpec → PPTX
    renderer.py                   # Engine 级渲染协调器
    render_profiles.py            # 固定工具与字体/镜像能力
    layout.py                     # 几何检查、文字/像素证据、异常分级
    reviews.py                    # 语义/视觉审核与完整绑定
    reports.py                    # findings、coverage、修复提示
    service.py                    # 注册操作、查询、领域桥接
  api/documents.py                 # 验证、生成/导入、渲染、审核、证据查询
```

模型仍放在 `storage/models.py`；事件/公共模型导出仍走现有 contracts/export；原生/文件副作用仍经持久协调器。不要把慢渲染塞到 Validator.run 的一个数据库事务里。

## 6. 先定义契约、来源和报告身份

### 6.1 内容契约与生成规格分开

ArtifactContract 说明必须交付什么；DocumentSpec 说明如何生成。生成 spec 不能降低已经确认的 required criteria。

```python
class MarkdownRequirements(ContractModel):
    dialect: Literal['commonmark-af-v1']
    required_sections: list[SectionRequirement]
    allow_raw_html: bool = False
    require_source_mapping: bool = True
    external_link_policy: Literal['offline', 'authorized_probe'] = 'offline'

class PptxRequirements(ContractModel):
    min_slides: int
    max_slides: int
    require_titles: bool = True
    require_notes: bool = True
    permitted_features_profile: str
    require_all_page_render: bool = True
    require_visual_review: bool = True
```

使用现有 Pydantic 基类、camelCase 别名、严格整数/布尔和长度限制。min/max、章节重复、页面 ID 唯一、引用成员重复等跨字段规则写 model_validator。

需求配置由已确认 PlanSpec 的 ArtifactContract/ValidatorSpec.config 或其受信版本化扩展持有。API 输入 `candidateId + validatorId/version + approvedConfigRef`，服务回读契约，不能客户端改 config 把缺章节或视觉审核变成非必需。

第一批真实 validator ID 建议为：

```text
markdown_structure@1 / markdown_resources@1 / markdown_sources@1
pptx_package@1 / pptx_content@1 / pptx_render@1 / pptx_layout@1
```

语义支持与视觉决定使用受信 ReviewRequest/Report，不伪装为代码能确定的格式验证器。ID 用统一常量，规划默认模板、registry、compiler、报告和 gate 一起更新。

### 6.2 DocumentBundle：相对路径只在固定资源包内解析

清单至少包含 projectId、runId、entryCandidateId/hash、entryRelativePath、contractHash、批准 scope、files[{relativePath,contentHash,size,mediaType,originRef}]、sourceRefs、schemaVersion、bundleHash。

Bundle hash 使用规范 JSON；清单按规范相对路径排序，无重复/大小写碰撞，每个对象哈希都验证。入口 Markdown `../assets/x.png` 可以规范解析到同一个包内；逃出包则拒绝。不能默认以原项目根、用户 HOME 或 renderer cwd 补找缺资源。

每个 SourceRef 包含 sourceId、类型、project/workspace/baseline/candidate/integration 版本、contentHash、行/页/符号范围、提取器版本和读取授权引用。网页来源必须有明确授权和保存的有界内容快照；仅 URL 不能证明正文已读或主张成立。

ResourceRef 包含 bundlePath、contentHash、mediaType、字节/像素限制和来源。上传资源与仓库资源相同名称但不同哈希，不可自动替换。

### 6.3 必须补齐验证报告指纹

现有报告新增/关联：

```text
candidateId / contentHash / contractHash
validatorId + validatorVersion + canonicalConfigHash
bundleHash + inputSourceVersionsHash
environmentFingerprint + implementationFingerprint
validationOperationId + dispatchClaim / reportHash
findingSetRef + coverageRef + evidenceRefs
```

`implementationFingerprint` 用发行代码/验证器构建标识；environmentFingerprint 包含镜像 digest、LibreOffice/Poppler 版本、字体清单 hash、架构、locale、DPI/导出选项。不能只填候选的旧 environment_hash 当渲染环境事实。

相同输入只可复用完整指纹相同的、已完成且对象仍有效的报告；operation unknown 不自动创建第二次渲染。旧报告缺 configHash，不回填一个推测值：保留 legacy，重新验证。

### 6.4 结构化问题与状态

```python
class DocumentFinding(ContractModel):
    code: str
    severity: Literal['error', 'warning', 'review_required']
    criterion_id: str
    location: DocumentLocation
    message: str
    evidence_refs: list[str]
    suggested_repair: str | None = None
```

location 用 Markdown 行号/章节 ID，或 PPTX 实际 slide ID/pageIndex/shapeId/relationshipId，不能解析自然语言定位。Finding 不包含可直接执行 shell 的“修复命令”。

检查状态统一 passed/failed/blocked/not_run；operation 状态另分 accepted/prepared/dispatching/succeeded/failed/unknown/needs_reconciliation/canceled。报告 waiting_review 是门禁状态，不与子检查 status 混用。

状态例子：章节缺失=failed；渲染器缺失=blocked；未授权外链检测=not_run；某布局情况只能人判断=review_required finding，必需视觉审核未到则门禁 waiting。可选检查未运行应公开记录，不声称全量验证。

### 6.5 数据表与旧接口迁移

建议复用现有 `ContentObjectRow`、`ArtifactCandidateRow`、`ArtifactValidationReportRow`、`EvidenceFingerprintRow`、outbox 和 events，新增的只是文档特有身份与持久任务：

| 表 | 关键字段 | 约束 |
| --- | --- | --- |
| document_bundles | id、project_id、entry_candidate_id、entry_content_hash、contract_hash、bundle_hash、manifest_object_ref、source_versions_hash | 内容不可变；同 bundle_hash 可以存储去重，访问仍按项目/候选授权 |
| document_operations | id、run_id、candidate_id、bundle_id、kind、request_key/hash、validator_id/version、config_hash、status、claim_token、dispatch_started_at、result_ref、error_code | 身份/操作/幂等键唯一；unknown 占执行槽；所有输入版本在派发前固定 |
| document_render_reports | id、operation_id、source_hash、bundle_hash、render_profile_hash、pdf_ref、page_set_hash、output_manifest_ref、status | 完成报告追加写；operation_id 成功结果唯一；page set 覆盖全部逻辑页面 |
| document_page_images | render_report_id、page_index、slide_id、image_ref/hash、width/height、layout_report_ref | `(render_report_id,page_index)` 唯一；索引使用 1-based 显示页，源 slide ID 单独保存 |
| document_review_requests/reports | request_id、review_type、candidate_hash、bundle_hash、render_report/page_set_hash、config_hash、合法主体/会话/分配绑定、expires_at、response_key/hash | 语义审核和视觉审核不同 request；重复响应必须认证并比较完整正文 |

数据库只保存受限 findings/coverage 摘要或对象引用，大日志/AST/page manifest 不塞到每条 events JSON。SQLAlchemy 模型、Alembic、role grants、API schema 和回归测试一起修改。

`ArtifactValidationReportRow` 的老 `status` 和公开 ValidationReportView 可能只允许 passed/failed/not_run，新增 blocked 需要同步数据库检查约束、Pydantic Literal、状态映射、CLI 和 gate，不能仅在 Python worker 返回 blocked 就认为可持久化。

Registry 不再让 `get(id)` 自动挑最新版本。增加 `get(id, version)`；旧 ID-only 调用仅可用于明确固定的基础兼容 profile，正式文档操作必须指定批准版本。已有历史报告不伪造新字段补成受信记录。

### 6.6 一条真实配置应如何传到底

例子：契约要求“概述、实施步骤、验证结果”三个章节，images 必须在 bundle 内、外链离线、来源支持需独立审核：

```json
{
  "id": "markdown_structure",
  "version": "1",
  "criterionIds": ["doc.sections"],
  "required": true,
  "config": {
    "schemaVersion": "1",
    "requiredSections": ["概述", "实施步骤", "验证结果"],
    "minimumSectionCharacters": 20,
    "allowRawHtml": false
  }
}
```

正式链路：PlanSpec 中的 ValidatorSpec → 确认后的 planHash/contractHash → ConfigResolver.validate_config → canonicalConfigHash → operation → validator → report → D10 facts → D12 manifest。validate 调用不允许在最后一个步骤把 config 丢成 `{}`，也不以 report 自带的 config hash 替代服务实际计算。

配置变化是计划/契约修订，需要正式确认；它不是一个“重新验证”请求可以随手放宽的参数。每条 finding 必须关联 criterionId；每个 required criterion 必须有适用检查或明确审核覆盖。

## 7. Markdown 解析和验证：具体写法

### 7.1 解析入口

新增 `MarkdownParser.parse(bundle, requirements) -> ParsedMarkdown`。它只读取 `DocumentBundle` 已列明的入口对象，设置 `max_bytes`、最大 token 数、最大嵌套深度和允许的 markdown-it preset；超限返回 blocked。

```python
md = MarkdownIt("commonmark", {"html": requirements.allow_raw_html})
md.enable(["table", "strikethrough"])  # 只打开版本化允许的扩展
tokens = md.parse(entry_text)
ast = build_bounded_ast(tokens, source_path=entry_path)
```

不要把 Markdown 原文交给 Jinja、Python eval 或浏览器执行。若要识别“不允许 HTML”这一契约违规，额外运行不输出 HTML 的 bounded 检查 pass 识别 html_block/html_inline；仅把 html=false 导致的转义文本当 AST 不能证明原文没有 HTML。若契约显式允许，使用独立注册净化器做白名单标签/属性净化，渲染预览仍在隔离资源中，不能执行脚本、事件属性、iframe 或任意 URL scheme。

`build_bounded_ast` 记录 token 类型、层级、行列、heading slug、链接目标、图片目标、代码 fence 语言和文本长度。原文输出用于审计要按候选对象 ID/受限片段读取，报告只保存 bounded 摘要。

### 7.2 章节检查

`check_markdown_structure(parsed, requirements, contract)` 返回 `DocumentCheckOutcome`：

1. 按 heading 层级建立章节树，重复 ID/非法跳级按配置处理。
2. 规范化标题只用于匹配，报告保留原始标题和行号；中文标题不要用英文 slug 反推原文。
3. 必需章节支持 exact heading、normalized heading 或明确 alias；同一 required criterion 不能由多个模糊标题重复满足。
4. 章节内容最小 token/文本长度、必须包含表格/代码块/列表等条件写成配置，不用正则在整篇原文中扫一遍。
5. 文档内代码块只验证声明的 fenced language/大小和必要结构，不执行其中命令。
6. HTML/脚本、隐藏控制字符、异常 Unicode 规范化、超长单行形成 finding；是否失败由契约策略决定。

输出每条 criterion 的 coverage：passed/failed/not_run，并绑定 AST 位置和 input hash。没有完整 coverage 的结构报告不能被 D10 当作“全部检查通过”。

### 7.3 链接、图片和来源

`check_markdown_resources` 把链接分成：

- `#anchor`：检查目标标题/显式 anchor 存在、唯一。
- 相对本地路径：只在 Bundle files 中解析，规范化后对比 hash，防止 `../` 逃逸和大小写歧义。
- `data:`：按大小/MIME 策略处理，默认禁止大 data URI。
- `http/https`：离线模式记 not_run 或 external_link_not_checked；authorized_probe 模式必须有单独网络授权、超时、响应大小/MIME/重定向策略和保存的 response evidence。网络探测复用已批准网络边界，每跳重新验证 scheme/host/端口/IP 和解析结果，阻止私网、loopback、云元数据及 DNS 重绑定；不把 HEAD 失败后无限 GET 作为补救。
- `javascript:`, `file:`, 自定义未知 scheme：failed/blocked，不让预览器调用。

`SourceClaim` 定义为 claimId、当前文档位置、主张文本 hash、sourceRefs、固定来源片段及其版本、判定范围和 reviewRequestId。审核记录 supported/unsupported/uncertain 是对该片段是否支持该表述的判断，不证明世界事实永远正确。来源读取无权时返回 blocked/needs_input，不能由生成模型猜测其正文。

“链接存在”与“引用主张有支持”分开。资源可达只证明对象被找到；`SourceClaim` 必须绑定来源片段、版本/hash、主张文本和审核/规则依据。自动规则不能把 URL 返回 200 推成内容正确。

`markdown_sources` 只检查声明的 SourceRef 是否完整、有权限、hash 与读取对象一致；D14 再使用这些引用建立可搜索索引。摘要交接只发送来源 ID/片段，而不是把整个文件或聊天历史广播给 Agent。

### 7.4 Markdown 安全预览

预览是派生对象，不能覆盖候选原文。生成：

1. 从 AST 生成安全 HTML；只允许白名单标签。
2. URL 用 `http/https` 或已解析的 bundle asset；外部图片默认不拉取。
3. 代码块 text-only；不运行 Mermaid、HTML script、内嵌 iframe 或自定义插件。
4. HTML 内容写 content-addressed object，记录 sanitizer/renderer version 和 source hash。
5. 预览检查失败不改变原候选状态；报告绑定预览对象和原文 hash。

## 8. PPTX 包、XML 和内容检查：具体写法

### 8.1 第一层：ZIP 安全预检

`PptxPackageInspector.inspect(bundle)` 在调用 `Presentation()` 前使用 `zipfile.ZipFile`：

```python
with zipfile.ZipFile(io.BytesIO(data)) as zf:
    infos = zf.infolist()
    assert len(infos) <= MAX_ENTRIES
    total_uncompressed = sum(info.file_size for info in infos)
    if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
        return blocked("pptx_zip_budget_exceeded")
    for info in infos:
        name = PurePosixPath(info.filename)
        if name.is_absolute() or ".." in name.parts or "\\" in info.filename:
            return failed("pptx_path_escape")
        if info.file_size > MAX_ENTRY_BYTES:
            return blocked("pptx_entry_too_large")
        if info.flag_bits & 0x1:
            return blocked("pptx_encrypted_zip")
```

上面只是预检骨架，不是完整安全解析器；不得依赖 `assert` 做生产限制（用显式异常/结果替换），因为优化模式可能移除断言。还要拒绝重复/大小写或编码归一化碰撞的条目、反斜杠/NUL/盘符、symlink ZIP 属性、未知压缩算法、CRC 错误和嵌套压缩包。读取解压流时按实际累计字节中止，不能只相信中央目录里声明的 file_size。

还要限制压缩比、嵌套/关系总数和图片解码预算。拒绝外部链接、宏/activeX/外部 OLE、危险自定义 XML 或不在允许部件清单内的扩展；明确支持的部件清单随 profile 版本管理。不要用 `extractall` 到用户目录；需要单件内容时用 `zf.open(info)` 有界读。PPTX MIME/内容类型和扩展名一致性先检查，但不把扩展名当作可信类型。

### 8.2 第二层：OPC 部件和关系图

使用 defusedxml 读取 `[Content_Types].xml`、`_rels/.rels`、`ppt/presentation.xml`、`ppt/_rels/presentation.xml.rels`、`ppt/slides/slide*.xml`、slide rels、notes、media 和 layout/master 相关部件。

检查：

- presentation 的 slideId → relationship → `ppt/slides/slideN.xml` 完整且无重复/悬空。
- relationship Target 以“关系所属 source part”的目录为基准规范解析。正常 `../media/image1.png`、`../slideLayouts/...` 不是 ZIP 条目穿越，应先按 OPC 规则解析再检查仍在包内；不简单禁掉所有 Target 的 `..`。重复 relationship ID、URI 编码歧义或目标内容类型不符均失败。
- 每个实际 slide 的 rels 目标在包内；target mode External 依据策略 blocked/not_run，不当作本地资源存在。
- notesSlide 与 slide 关系正确；需要备注时每页都要有非空规范文本或明确“此页不适用”规则。
- 图片关系目标是包内合法 media，MIME/扩展/真实签名和尺寸有界；不读取超限像素。
- 图表、表格、组形状和文本框只按 profile 支持矩阵处理；不支持的特性必须 finding/blocked，不能静默丢失。
- XML 实体、DTD、外部 schema/URI 都拒绝；namespace 不匹配不能用 local-name 猜成功。

把关系图解析成 `PptxPackageGraph`，其 hash 进入报告。结构检查不等于视觉布局检查。

### 8.3 第三层：页面内容和备注

`check_pptx_content(graph, requirements)` 通过稳定 slide index + shape ID 定位：

- 页数在 min/max 内，实际页序使用 presentation 的 slide ID list，不按 `slide1.xml` 文件名排序。隐藏页显式作为契约字段；初版默认禁止隐藏页，或明确要求导出包含隐藏页并有一对一映射，不能让 PDF 少页时猜测页对应关系。
- 必需标题：按 title placeholder 或 profile 指定标题 shape 识别；不以页面第一段文本猜标题。
- 验证备注先检查 ZIP 关系和 `slide.has_notes_slide`。不要直接访问 `slide.notes_slide` 判断存在性：python-pptx 的此访问可能创建 notesSlide，验证器会意外“修复”输入。[S6]
- 备注：用 notesSlide 的文本 body，去除控制字符后检查最小长度/来源标记；不可把 speaker notes 的默认占位当有效备注。
- 表格：行列在限制内，每个必需表头/关键列按契约验证；不读取合并单元格为空就自动补值。
- 图片：引用存在、像素/比例/透明度符合 profile；内容语义另交审核。
- 文本：编码/字体声明/字符计数和超出页面文字量作为 finding；字体是否实际可渲染交给 render profile。

固定页证据：每页返回 `slideId`, `pageIndex`, `shapeIds`, `textHash`, `notesHash`, `resourceRefs`, `findingRefs`。修改任意页面或备注会改变输入/报告 hash。

## 9. PPTX 生成：怎样写才可回读

### 9.1 从严格 SlideDeckSpec 生成

新增 `PptxGenerator.generate(spec, output)`，输入是经过 Pydantic 校验的结构化模型，而不是 Agent 提交的任意 Python 代码或模板路径：

```python
class SlideSpec(ContractModel):
    slide_id: str
    title: str
    body_blocks: list[TextBlock | TableBlock | ImageBlock]
    notes: str
    layout_profile: str
    source_refs: list[SourceRef]
```

生成前检查 slide_id 唯一、资源引用属于 Bundle、字体/layout profile 已注册、notes 规则、页面数量和文本预算。生成器只读取对象存储中的资源，输出到固定 scratch；禁止 `eval`、模板 import、任意路径写入和隐式联网。

Markdown 的平台规则生成器同样接受结构化 MarkdownDocumentSpec（章节/blocks/source refs），用固定 writer 输出 UTF-8；先验证数据再写文件，不把内容拼成可执行模板。外部 Agent 已生成的 Markdown 可以直接走导入和验证，无须强制转换成 spec。

用 python-pptx 时显式设置 slide size、layout、字体、margin、paragraph spacing、图片锁定比例；每一页创建稳定的标识（例如 shape name 加受控独立 SourceMap 映射），并把源引用放到内部 mapping/notes 的结构化区。用户可见备注与机器 mapping 分开，机器映射优先保存为独立 SourceMap 对象并绑定 PPTX hash，避免在 notes 中泄露内部路径/权限信息。

备注写入后立刻回读 `slide.notes_slide.notes_text_frame`，检查实际文本。生成器成功只表示形成 zip，不表示内容/视觉通过。

### 9.2 PPTX 回读和确定性

生成后重新以 ZIP/XML 和 python-pptx 打开，不信任内存中刚构造的对象：

1. ZIP 预算/关系图重新检查。
2. 页面序列、标题、备注、资源 hash 重建。
3. 规范化 package graph/hash：规范化策略只对明确的无语义元数据忽略，不通过全局删除 relationship ID/改写 XML 造“相同文档”；保持每条关系目标与引用结构。无法证明等价时保守按不同内容处理。
4. 重新生成同一 spec 可比较语义 hash；二进制包 hash 可不同，要单独保存。语义 hash 仅用于解释变化/缓存线索，不能使原候选 contentHash 和审核绑定失效；包字节改变仍产生新候选，初版重新验证。

## 10. 渲染、字体和逐页布局证据

### 10.1 RendererProfile

定义版本化 `RendererProfile`：

```text
profileId: libreoffice-impress-v1
image: ghcr.io/...@sha256:<digest>
libreofficeVersion
popplerVersion
fontManifestHash
locale=zh-CN
DPI=144
pageSizePolicy
network=none
readOnlyInput=true
scratchLimit
```

镜像 digest 和字体清单是证据的一部分。字体 profile 中包含字体文件 hash、family/style、fallback 规则与许可证。先从显式 runs、theme 字体和继承布局解析实际所需字体，再在固定镜像内检查安装和 cmap/glyph 覆盖。只看到 `font.name` 或 `fc-match` 返回某个 fallback 不证明没有缺字；组合文本/emoji/字体替换的不确定情况记录 review_required。

可把 `pdffonts`/受限 PDF 文本提取作为辅助证据，必要时添加并锁定 fontTools 等明确依赖；不能在 Python 进程中以图片 OCR 就声称全部字体正确。自动识别明显缺字/空文字是启发式，中文密集样本和实际逐页视觉审核仍须保留。开发机没有固定镜像时，profile 状态是 unsupported/not_run，不能拿本地偶然生成的 PNG 说 R16 通过。

### 10.2 三段式渲染协调器

新增 `request_render`、`process_render`、`reconcile_render`：

1. 短事务创建 RenderOperation，绑定候选 hash、bundle hash、renderer profile、输出目录、请求 hash，写 outbox。
2. Worker 事务外调用受控 renderer；禁网络、只读输入、独立 scratch、有界 stdout/stderr、进程树可核对。
3. 短事务按 claim token 写 RenderReport、PageImageRef、事件和下一步；unknown 进入 recovery，不重启同一渲染。

输出目录固定 `state/render/<candidateId>/<operationId>/`，不能使用用户原项目根。每个 PNG/JPG 写入对象存储，报告只保存 object hash/ref。

LibreOffice 导出 PDF 后用 `pdfinfo` 核对页数，再用 Poppler `pdftoppm` 生成每页图片；禁止 `-singlefile` 作为多页验收实现。页面数少于预期、PDF 页数和关系图不一致都失败。

### 10.3 自动布局检查的边界

对每页图片只做稳定、可解释检查：空白页、图片解码失败、像素尺寸、极端黑/白比例、文本框/shape 几何明显越界、重叠矩形（排除背景/模板层）、文本截断线索。输出 pageIndex、算法/profile 版本、阈值和证据图。

自动像素启发式不能证明“审美正常”或所有文字可读。视觉质量为必需时，创建独立视觉 ReviewRequest，审核者看到固定 page images 和 PPTX hash；审核通过绑定版本，重新渲染或字体变化使旧审核失效。

## 11. Markdown/PPTX 验证器怎么注册

### 11.1 ValidatorAdapter 接口

扩展 D06 registry：

```python
class DocumentValidator(Protocol):
    validator_id: str
    version: str
    artifact_kinds: frozenset[str]

    def validate_config(self, config: dict[str, Any]) -> CanonicalValidatorConfig: ...
    def build_request(self, candidate: FrozenCandidate, bundle: DocumentBundle, env: ValidatorEnvironment) -> ValidationRequest: ...
    def run(self, request: ValidationRequest) -> ValidationResult: ...
```

`validate_config` 清洗默认值并形成 canonical config hash；未知键/非法路径/不支持 renderer 显式拒绝。`build_request` 只能引用冻结对象和 D07/D12 固定资源，不能接收用户提供的绝对 cwd。

首批 profiles：

```text
markdown_structure@1
markdown_resources@1
markdown_sources@1
pptx_package@1
pptx_content@1
pptx_render@1
pptx_layout@1
```

每个 profile 的 required capabilities、是否需要网络/renderer/视觉审核、输入/输出预算和报告 schema 需在 registry 固定。不要让一个 `document_validator` 根据输入后缀动态跳过检查。

### 11.2 Markdown validators

`markdown_structure@1`：AST 章节树、要求、代码块语言、HTML policy、文本预算。

`markdown_resources@1`：Bundle 内路径/图片/锚点、MIME/hash、外链策略；离线外链记 not_run，不伪造可达。

`markdown_sources@1`：每个 claims/source ref、来源对象 hash、范围和权限；只能检查声明和可回读证据，不能判定观点真实。

### 11.3 PPTX validators

`pptx_package@1`：ZIP 预算、路径、部件/关系、XML 安全、宏/OLE/外部目标。

`pptx_content@1`：实际 slide sequence、标题、备注、表格、图片关系、资源和内容预算。

`pptx_render@1`：固定 renderer 运行、页数、图片对象、renderer/output hash；缺 renderer = blocked/not_run。

`pptx_layout@1`：几何/像素启发式和 page evidence；视觉审核另算。

Validator result 不能直接写 ArtifactCandidateRow.verified。由 D06/D10 服务在事务外结果落账后，根据所有必需 validator、来源、环境、审核和版本重新聚合。

## 12. 持久操作、权限和队列怎样接

### 12.1 API 只创建意图

建议端点：

| 路由 | 作用 | 返回 |
| --- | --- | --- |
| POST `/candidates/{id}/document-bundles` | 根据冻结候选和已批准资源清单生成 bundle | 202 + bundle operation |
| POST `/candidates/{id}/document-validations` | 选择已批准 validator profile/config 引用 | 202 + validation operation |
| POST `/candidates/{id}/pptx-render` | 选择固定 RendererProfile | 202 + render operation |
| GET `/document-operations/{id}` | 查询 bundle/parse/validate/render/reconcile | 持久状态和安全错误 |
| GET `/candidates/{id}/document-reports` | 版本、配置、输入、finding 和证据引用 | 分页报告 |
| GET `/document-reports/{id}/pages` | PPTX 每页图片/几何报告的授权视图 | 只读对象引用 |
| POST `/document-reviews/{requestId}/responses` | 受信语义/视觉审核 | 绑定请求的报告 |

请求只能指定 candidateId、artifact kind、已确认 `validatorProfileRef`、idempotencyKey 和允许范围。不能提交 `passed`、绝对路径、任意 shell、字体目录、renderer image、外链 allow-all、sourceBindings 或 review identity。

API 事务只锁 Run/候选必要行，核对 current plan/assignment/stage/candidate hash、D10/D12 版本和权限，然后写 operation/outbox。不能在 HTTP UOW 中解析大文件、调用 LibreOffice、访问网络或执行 markdown preview。

同一个 operation key 同请求回放原结果；同 key 不同 canonical request hash 返回 409。claim 后可能已有外部/文件副作用的状态不按租约自动重投。

### 12.2 队列和消费者

新增受信 intent：

```text
document.bundle_build
artifact.document_validate
document.render
document.reconcile
document.review_dispatch
document.manifest_refresh
```

每个 payload 都有 `operationId`, `candidateId`, `contentHash`, `bundleHash`, `validatorId`, `validatorVersion`, `configHash`, `rendererProfileId`（适用时）、`taskVersion`。dispatcher、Blueprint、control worker 三者成对注册；普通 queue worker 不取得 app 写权限或签名密钥。

消费者分三段：

```text
claim prepared → commit claim/dispatch intent
→ transaction outside parser/renderer/network probe
→ commit report / unknown / recovery wake
```

DocumentBundle 构建通常是纯文件对象读取，但仍须有 bounded operation；render/authorized link probe 更不能放数据库事务内。报告写入时用 candidate/bundle/config/environment 条件更新；输入改变或 claim 失效，保存 stale/unknown，不把旧结果改成当前 passed。

### 12.3 权限模型

- 用户/平台：可选择已确认契约和提交验收决定。
- 开发 Agent：只能写自己的 D09 工作区、按当前 scope 写候选；不能写验证报告、manifest、review verdict。
- Markdown validator：只读冻结对象和 bundle 资源；离线模式无网络。
- Link probe：独立授权 scope、域名/方法/超时/响应大小和审计；默认不启用。
- PPTX renderer：固定 renderer profile，只读输入，scratch 可写，网络禁用；不能读取用户 HOME、数据库或 API bearer。Markdown preview 不默认加载外部 CSS/fonts/images；不因浏览器显示图片就把网络权限绕过。
- 视觉审核者：只读固定渲染页图和 PPTX hash；审核结果用短期受信票据提交。
- D06/D10/D12 service：唯一可以根据完整证据聚合 verified/released/deliverable 的领域服务。

资源下载、页图预览和日志按 ID 授权，不能通过 `workspaceRoot`、`sourceRoot` 或任意 path 查询。内部长期 token 不进入 PPTX notes、Markdown 来源、报告和图片。

## 13. D10/D12 如何接入

### 13.1 D10 阶段门禁

阶段提交后，D10 worker 为产物契约生成必需 validator operations：

1. 从 ArtifactContract 读取 `kind`, `validators`, `criteria`, `independentReview` 和 canonical config。
2. `ArtifactService.freeze_candidate` 只冻结真实对象。
3. 为每个 required profile 建 operation；同候选/版本/config/environment 的已有完整报告可复用，legacy/no-config 报告重新跑。
4. 报告全部落账后，按 `{candidateId,contentHash,contractHash,configHash,environmentHash,inputBundleHash}` 聚合。
5. 需要语义审核/视觉审核的候选，创建独立 ReviewRequest；review 缺失是 waiting，不是 passed。
6. `StageService._facts` 只接受当前 candidate 和完整报告集合；候选哈希或 config/environment 变化使旧报告失效。

Markdown `sha256_presence + utf8_text` 只能证明对象和编码；它不能替换 `markdown_structure`。PPTX `pptx_package` 通过不能替换 `pptx_render` 或视觉审核。

### 13.2 D12 集成交付

D12 selection 的 `source_bindings` 对文档单文件保留 candidateId/contentHash/contractHash；不要把 Markdown 变成 full-tree member。PPTX 图片/备注等内部资源必须在 DocumentBundle 中列出并参与 bundleHash。

`DeliveryManifestPayload.members` 具体列：

- Markdown 成员：kind=markdown、objectHash、sourceCandidateRef、sourceReleaseRef、required validators/review refs。
- PPTX 成员：kind=pptx、objectHash、renderedPageSetRef、renderProfileHash、required validators/review refs。
- 每个成员的 technical status 由真实适用检查决定；没有把代码 pytest 硬套到文档上。

Manifest 的 checks 记录 validator ID/version/configHash/reportHash/evidenceRefs；reviews 记录 request/report/bindingFingerprint。用户验收只绑定当前 version/manifest/revision，不能把旧文档报告拼给新 PPTX。

D12 集成构建是否包含文档由 selection 和交付契约明确：单文件产物可以作为独立 members；若文档与代码必须一起验收，声明共享 integrationPolicy，但仍保留各自检查集合。一个代码失败不能抹掉独立 Markdown 的真实 passed，但共享发布门槛可按已确认策略阻塞完整接受。

## 14. 生成、导入、返工和修复流程

### 14.1 生成

平台从规则/模板生成只产生 `DocumentSpec` 和受限任务意图；真正内容可由外部 Agent 在 D09 workspace 生成。若以后平台内置生成器，走 D01 ModelGateway、D04 模型/文件授权、D06 freeze，不在文档服务中直接调用任意模型。

生成过程产生：specHash、source refs、tool/profile version、output content hash、generation operation、usage/unknown cost。生成完成不能绕过 parse/resource/render validators。

### 14.2 导入

导入对象先做：扩展名与真实 MIME、大小、ZIP/文本安全、内容 hash、资源清单。导入到平台对象存储后才解析；不在用户原目录直接读取全部文件。导入的 PPTX 即使由可信模板生成，也必须重新检查包、内容、渲染，不能读取生成方自报 metadata 作为证据。

### 14.3 返工

finding 使用 `criterionId + location + evidenceRefs + suggestedRepair` 形成定向 `task.rework`。开发实例只收到允许修改范围、固定候选/报告引用和新 attempt；原候选 immutable。修复后：

```text
new attempt → stop proof → new candidate → new bundle/render → rerun affected + dependent checks → new review → new gate
```

只重跑受影响 validator 的条件是输入/config/environment/implementations/依赖检查仍完全相同并有复用证据；初版可以全部重跑，不能为了省时间复用不匹配报告。旧报告保留为历史，不能被更新覆盖。

### 14.4 手工观察和用户决定

自动布局检查只能给 review_required；平台生成固定页图和 finding 后创建视觉 ReviewRequest。审核者确认的是该 `candidateId + pptxHash + renderProfileHash + pageSetHash`，不是一个可移动下载链接。人工接受记录为审核证据，不把机器状态改成 passed；D10/D12 evaluator 在读取完整事实后决定门禁。

## 15. 错误码和报告示例

建议稳定错误码：

```text
DOCUMENT_KIND_MISMATCH
DOCUMENT_BUNDLE_STALE
MARKDOWN_PARSE_LIMIT
MARKDOWN_REQUIRED_SECTION_MISSING
MARKDOWN_ANCHOR_MISSING
MARKDOWN_RESOURCE_ESCAPE
MARKDOWN_EXTERNAL_NOT_CHECKED
SOURCE_REF_UNAUTHORIZED
PPTX_ZIP_BUDGET_EXCEEDED
PPTX_PATH_ESCAPE
PPTX_RELATIONSHIP_MISMATCH
PPTX_EXTERNAL_TARGET
PPTX_NOTES_MISSING
PPTX_SLIDE_COUNT_MISMATCH
PPTX_RENDERER_UNAVAILABLE
PPTX_RENDER_FAILED
PPTX_PAGE_SET_MISMATCH
PPTX_LAYOUT_REVIEW_REQUIRED
DOCUMENT_VALIDATION_EVIDENCE_STALE
DOCUMENT_REVIEW_BINDING_MISMATCH
DOCUMENT_OPERATION_UNKNOWN
```

一个结构报告应能回答：候选是什么、哪一版契约/配置、读了哪些对象、解析器/环境版本、哪些 criterion 覆盖、每条 finding 在哪里、哪些资源未检、报告 hash 和下一步修复是什么。

```json
{
  "candidateId": "cand_doc_1",
  "contentHash": "…",
  "validator": {"id": "markdown_structure", "version": "1", "configHash": "…"},
  "bundleHash": "…",
  "environmentFingerprint": "…",
  "status": "failed",
  "coverage": [{"criterionId": "intro", "status": "passed"}],
  "findings": [{"code": "MARKDOWN_REQUIRED_SECTION_MISSING", "location": {"line": 42}, "severity": "error"}],
  "evidenceRefs": ["object:report_1"]
}
```

`status=passed` 也要有完整 coverage；`not_run` 外链和 `review_required` 不能被 serializer 丢掉。

## 16. 失败和安全测试矩阵

| 场景 | 输入/故障 | 必须结果 |
| --- | --- | --- |
| Markdown 缺章节 | 真实 AST 缺 required heading | failed，行号 finding |
| heading 重复/跳级 | 中文标题和重复 slug | 按契约 finding，不误合并 |
| HTML/脚本 | script、事件属性、javascript URL | blocked/failed，预览不执行 |
| 相对路径逃逸 | `../secret.png` 或大小写碰撞 | resource escape，不能读项目外 |
| 外链离线 | http URL 未授权 | not_run，不能 passed |
| 外链授权 | 重定向/超时/超大响应 | bounded failure/not_run，有审计 |
| 伪引用 | SourceRef hash/范围不存在 | failed，不能把 URL 当来源 |
| PPTX 压缩炸弹 | 高压缩比/超大展开/加密 zip | blocked，未调用高层解析器 |
| PPTX 关系错误 | 悬空 slide rel/外部 target | failed/blocked，定位关系 ID |
| PPTX 备注缺失 | 必需备注少一页 | failed，页码明确 |
| PPTX 资源 | 缺图/错误 MIME/超像素 | failed/blocked |
| 多页渲染 | 3 页只生成 1 张 PNG | failed，page set 不一致 |
| 字体缺失 | renderer profile 无字体 | blocked 或 finding，不能继续 passed |
| 渲染超时 | 子进程仍有 child | unknown/recovery，不重发同 operation |
| 布局异常 | 越界/空白/明显重叠 | finding 或 failed，阈值入报告 |
| 视觉审核旧重放 | 旧 PPTX/render hash | binding mismatch |
| 修复后旧报告 | 新 candidate hash | 旧 report 不匹配 |
| 候选篡改 | object hash 改变 | content_integrity_failed |
| 配置变更 | 同候选换 required sections | config mismatch，重跑 |
| D10 复用 | legacy 无 config | block/revalidate |
| D12 交付 | markdown passed、pptx blocked | 成员状态分开，完整 manifest 按策略阻塞 |
| 权限撤销 | 来源/资源 grant 失效 | 不可回读/重新验证，旧结果失效策略明确 |
| 日志/报告泄露 | bearer/绝对路径/原始命令 | 脱敏或只存受限 objectRef |

### 16.1 最小纵向场景

用真实临时文件和资源对象：

1. 生成一个含中文标题、二级章节、表格、代码块、图片和 SourceRef 的 Markdown；另生成缺章节/逃逸资源的负样本。
2. 生成至少 3 页 PPTX，包含中文、图片、表格和每页 notes；另制造断关系、缺 notes、坏图片和字体缺失样本。
3. bundle/freeze 两类候选，运行 Markdown validators、PPTX package/content validators。
4. 在固定 renderer profile 中渲染全部 PPTX 页，保存 page images 和布局报告。
5. 对一项自动不能决定的内容建立审核 request，提交版本绑定审核。
6. 接入 D10 candidate reports，再接 D12 manifest；旧候选/旧 render report 不能复用到修复版本。
7. 用户只接受一个 markdown member 时，保留 blocked PPTX 和未决定范围，不把 Run 标 completed。

替身/本机 smoke 只证明平台机制；R16 需要固定 renderer 真实正反样本、许可/字体记录和人工逐页样本证据。

## 17. 拆成十五个开发任务

### D13-01：契约和 profile 注册表

**文件**：contracts/documents.py、contracts/artifacts.py、artifacts/validators.py、contracts/export.py。

**做法**：定义 DocumentBundle、SourceRef、ResourceRef、requirements、finding、operation、RendererProfile；registry 用 `(validator_id, version)` 查找，拒绝动态 fallback。

**完成**：schema 导出、错误配置拒绝、版本 hash 稳定、文档/代码 validator 不混淆。

### D13-02：对象和来源 bundle

**文件**：document_artifacts/bundle.py、sources.py；复用 artifacts/store.py。

**做法**：锁 candidate/config，读取允许对象，建立相对路径/资源/来源清单并计算 bundleHash；全量大小/文件/路径预算。

**完成**：路径逃逸、跨项目对象、hash 变化和权限撤销测试。

### D13-03：Markdown parser/structure

**文件**：markdown_parser.py、markdown_checks.py。

**做法**：markdown-it 固定 preset，token → bounded AST，章节/代码/HTML/文本预算检查。

**完成**：中文标题、别名、重复章节、缺章节和行号 finding 正反样本。

### D13-04：Markdown resources/sources/preview

**文件**：markdown_checks.py、markdown_preview.py、sources.py。

**做法**：bundle 内资源 hash，anchor，URL policy，SourceRef 范围和安全 HTML 预览。

**完成**：offline 外链为 not_run，`javascript:`/escape 被拒，预览无脚本。

### D13-05：PPTX ZIP/XML package inspector

**文件**：pptx_package.py、pptx_checks.py、reports.py。

**做法**：ZIP 预算、路径/压缩比、defusedxml 部件和关系图，拒绝宏/OLE/外部目标。

**完成**：真实坏包、压缩炸弹、关系错误、外部实体样本。

### D13-06：PPTX content/notes/media

**文件**：pptx_checks.py、contracts/documents.py。

**做法**：实际 slide sequence、titles、notes、表格、图片和资源引用检查；定位到 slide/shape/relation。

**完成**：缺备注、缺图、页数/标题/表格负例。

### D13-07：PPTX 受控生成和回读

**文件**：pptx_generation.py、imports.py。

**做法**：SlideDeckSpec → python-pptx；显式 layout/font/margin；保存后 ZIP/XML/python-pptx 回读，保存 source mapping。

**完成**：中文、图片、表格、备注正样本；再生成语义 hash 可解释。

### D13-08：RendererProfile 和渲染 worker

**文件**：render_profiles.py、renderer.py、integration/processes.py、queue/tasks.py、queue/dispatcher.py。

**做法**：固定镜像/版本/字体 hash；三段式 render operation；PDF 页数 → 全页 PNG；输出对象保护。

**完成**：真实 renderer 逐页、超时 child/unknown、旧 render 不重发。

### D13-09：布局检查和页面证据

**文件**：layout.py、reports.py、contracts/documents.py。

**做法**：几何/像素/空白/重叠启发式，阈值和算法版本进入 hash；明显异常转 finding/review_required。

**完成**：页面级 findings、page set hash、自动检查边界说明。

### D13-10：ArtifactService/D06 validator 接口

**文件**：artifacts/validators.py、artifacts/service.py、storage/models.py、迁移。

**做法**：验证操作事务外执行；报告补 config/bundle/environment/operation 指纹；重投和 legacy 证据严格处理。

**完成**：同候选不同配置不能复用，unknown 不重发，旧报告不改写。

### D13-11：D10 阶段联动

**文件**：stages/worker.py、stages/service.py、driver/submissions.py。

**做法**：按 artifact kind 生成 required profiles，报告齐全后再聚合；结构/资源/渲染/审核事实分开。

**完成**：Markdown 缺章节和 PPTX 缺页图均阻塞；D10 不能由 sha256_presence 独占通过。

### D13-12：D12 manifest/acceptance 联动

**文件**：delivery/manifest.py、delivery/acceptance.py、integration/reviews.py。

**做法**：文档成员、page set/render hash、SourceRef、validator/review refs 进入 manifest；完整/部分接受按成员和共享策略校验。

**完成**：markdown 可独立接受、pptx blocked 时完整接受按策略阻塞；新版本旧接受失效。

### D13-13：API/CLI/日志/预览

**文件**：api/documents.py、api/logs.py、cli/main.py、schemas。

**做法**：API 只创建意图/查询对象；页图和报告按 ID 授权；日志/路径脱敏；CLI JSON 稳定。

**完成**：无任意路径、无 bearer 入报告/notes、幂等/版本冲突正确。

### D13-14：环境、许可和样本资产

**文件**：environment/verify.py、environment/README.md、samples/d13/、docs/validation/。

**做法**：固定 renderer 镜像 digest、LibreOffice/Poppler/字体清单和许可；正反样本不含真实秘密。

**完成**：逐页 PNG、报告、环境 fingerprint、许可记录齐全。

### D13-15：故障矩阵和 R16 证据

**文件**：tests/unit/test_d13_*.py、tests/integration/test_d13_*.py、docs/reviews/。

**做法**：真实文件/ZIP/XML、临时 PostgreSQL、真实 renderer、人工视觉记录分层验证；标清 unsupported/not_run。

**完成**：第 16 节场景全部覆盖，至少 Markdown 和 PPTX 各一套正反样本，真实逐页审核证据可追溯。

## 18. 验证命令和资源约束

```powershell
.\environment\dev.ps1 run ruff check src tests scripts migrations
.\environment\dev.ps1 run ruff format --check src tests scripts migrations
.\environment\dev.ps1 run mypy src
.\environment\dev.ps1 run pytest
.\environment\dev.ps1 run agentforge export-contracts
```

此前环境检查曾观测到可用内存约 1.2 GiB，这是历史值，本次未重新检查，不能当作当前资源状态。启动前读取实际可用内存；D13 渲染从低并发开始，默认 renderer 并发 1，单文档页数、展开 ZIP、图片像素、PNG 总字节、日志、scratch、进程树都有上限。失败时释放对象/临时目录，unknown 的操作保留证据并交 D11 recovery。

渲染和外链检查都需要明确资源：没有固定镜像/字体/网络授权时记录 blocked/not_run。许可记录至少包含 renderer image digest、LibreOffice/Poppler 版本、字体来源与许可证、Markdown/PPTX 库版本、样本来源。

## 19. 开始写代码的第一步

先做 D13-01～D13-02，不要先写 PPTX 渲染：

1. 定义文档契约、validator profile、SourceRef/ResourceRef 和 finding。
2. 把一个已有冻结 Markdown 候选构造成 bundle，验证路径、对象 hash、来源和权限。
3. 再写 Markdown AST 结构检查，让 D06 报告能保存 config/bundle/environment 指纹。
4. 之后写 PPTX ZIP/XML 检查，再接固定 renderer。
5. 最后接 D10/D12，不先开放一个会把文件标成 passed 的独立 API。

第一个可演示纵向用例应该是：

```text
冻结 Markdown → bundle → 缺章节 finding → 定向返工 → 新候选
→ 结构/资源通过 → D10 放行 → D12 manifest → 用户接受
```

第二个才是：

```text
生成 3 页含中文/图片/表格/备注 PPTX → ZIP/XML/content 检查
→ 固定 renderer 全页 PNG → layout finding/视觉审核
→ D10/D12 版本绑定交付
```

## 20. 来源和适用说明

本地依据：D13 分批方案第 15 节、主开发文档 BE-09、D14/BE-17 交界、R16 验收标准、D06/D10/D12 当前代码和 D11～D12 修复报告。文中新增模块/表/契约/拆分是工程设计，不表示已有实现。

- S1：ShareAI s03 Permission 的“深入 CC 源码”：`https://learn.shareai.run/zh/s03/`。用于类型化权限结果、参数验证与执行前门控。
- S2：ShareAI s13 Background Tasks：`https://learn.shareai.run/zh/s13/`。用于慢任务、输出对象、完成通知分离。
- S3：ShareAI s16 Team Protocols：`https://learn.shareai.run/zh/s16/`。用于 requestId、结构化审核响应和执行门控分离。
- S4：ShareAI s18 Worktree Isolation：`https://learn.shareai.run/zh/s18/`。用于 cwd/workspace/session 分离。
- S5：markdown-it-py 官方使用/安全文档：`https://markdown-it-py.readthedocs.io/en/latest/using.html`、`https://markdown-it-py.readthedocs.io/en/latest/security.html`。CommonMark 默认允许 HTML；本方案显式关闭并约束可选扩展。实施按锁文件固定版本。
- S6：python-pptx 官方 Notes Slides 文档：`https://python-pptx.readthedocs.io/en/latest/user/notes.html`。备注生成后回读；验证存在性用 has_notes_slide，避免访问属性隐式创建备注页。
- S7：Python 3.13 官方 zipfile 文档：`https://docs.python.org/3.13/library/zipfile.html`；受限 XML 使用项目既有 defusedxml。包预算和实际解压流都要有限制，ZIP 安全不等于视觉通过。
- S8：当前 `environment/verify.py` 的 LibreOffice/Poppler smoke 仅作为环境起点；D13 必须扩展为真实逐页、多页正反样本和固定 renderer 证据。

“深入 CC”用于借鉴结构化协议、后台通知、权限与工作目录边界，不是 AgentForge 调用的公开 CC API。真实外部 Agent、渲染器和内容语义仍以本项目自己的授权、固定输入、报告、审核与 D10/D12 门禁为准。
