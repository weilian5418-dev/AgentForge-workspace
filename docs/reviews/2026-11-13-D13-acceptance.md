# D13 验收证据（R16 产物部分）

日期：2026-11-13。对应计划：`docs/plans/D13_Markdown与PPTX产物适配_详细实现方案_2026-11-13.md`。

## 已实现能力

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| D13-01/02 契约与 Bundle | done | `contracts/documents.py`, `document_artifacts/bundle.py`, `tests/unit/test_d13_documents.py` |
| D13-03 Markdown 结构 | done | `markdown_parser.py`, `markdown_checks.py`, `test_d13_markdown_structure.py` |
| D13-04 资源/预览/来源 | done | `markdown_resources.py`, `markdown_preview.py` |
| D13-05/06 PPTX 包与内容 | done | `pptx_package.py`, `pptx_checks.py` |
| D13-07 受控生成回读 | done | `pptx_generation.py` |
| D13-08/09 渲染与布局 | done（缺工具时 not_run） | `renderer.py`, `layout.py`, `render_profiles.py` |
| D13-10 报告指纹 | done | 迁移 `20261113_0019`, `ArtifactService.verify` config/bundle hash |
| D13-11 D10 联动 | done | `stages/worker.py` 传 version+config；`_facts` 按 config_hash 匹配 |
| D13-12 D12 | 部分 | 文档成员仍走既有 member/check；未新增独立 page-set manifest 字段（后续可扩） |
| D13-13 API/CLI | done | `api/documents.py`, `agentforge document *` |
| D13-14 样本 | done | `samples/d13/`, `docs/validation/d13-samples.md` |
| D13-15 测试 | done | `tests/unit/test_d13_*.py` |

## 明确边界

- Host 无 LibreOffice/Poppler 时 `pptx_render`/`renderer` 为 **unsupported/not_run**，不得宣称逐页视觉验收通过。
- `blocked` 写入旧报告表时映射为 `not_run`（完整 blocked 持久化需后续约束迁移）。
- Markdown `markdown_resources` 在 stage worker 用单文件 bundle；多资源包需显式 files 清单。
- 语义/视觉审核绑定在 `document_artifacts/reviews.py`，不伪装为确定性格式验证器。

## 建议回归命令

```powershell
.\environment\dev.ps1 run pytest tests/unit/test_d13_*.py -q
.\environment\dev.ps1 run agentforge document renderer-status --json
.\environment\dev.ps1 run agentforge document check-markdown samples/d13/good.md --json
```
