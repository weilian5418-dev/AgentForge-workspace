# D14 故障矩阵执行记录

日期：2026-11-13。对照计划 §20.1。

图例：`unit` = 已有单元测试；`code` = 代码路径具备拒绝逻辑待 integration；`deferred` = 需真实 PG/队列/纵向任务。

| 场景 | 结果 | 证据 |
| --- | --- | --- |
| 跨实例/跨角色查询 | unit pass | `test_d14_fault_matrix.test_cross_role_path_search_no_leak` |
| 伪造实例主体 | unit pass | `test_user_cannot_spoof_agent_instance` |
| 前缀目录碰撞 | unit pass | `test_prefix_directory_collision` + scopes 单测 |
| 同 hash 跨项目 | unit pass | `test_same_hash_different_project_binding` |
| 搜索后撤权限 | code | `read_slice` / `authorize_*` 每次重查；缺 integration 撤 grant 时序 |
| 索引过期 / 同路径换文 | code | binding/hash 校验；`stale_for_current_binding` |
| 删除/重命名 | unit pass | `invalidation.diff` path_rebound |
| 活动文件无快照 | code | `workspace_point` → `source_not_snapshotable` |
| 秘密排除 | unit pass | exclude + slice deny |
| .ignore 扩权 | code | 平台 deny 不读 ignore 扩权（未接 ignore 执行器） |
| rg `--pre` 注入 | unit pass | `build_literal_argv` |
| rg 出错/超时 | code | `RgRunResult.error_code` / timeout |
| 超大/二进制 | code | exclude `file_too_large` / `binary_nul` |
| 中文/emoji/CRLF | unit pass | offsets / symbols / slice tests |
| Python 语法错 / JS grammar | unit pass | symbols tests |
| PPTX 无渲染 | unit pass | extracts `evidence_visual=not_run` |
| 坏 PPTX | unit pass | package not clean |
| 原对象损坏 | unit pass | `source_integrity_failed` |
| 半建索引 | unit pass | incomplete staging → partial，不 ready |
| 接收者变化 | unit pass | `validate_recipient_binding` |
| mandatory 超限 | unit pass | budgets |
| token counter 不明 | unit pass | `strict_token_bound_without_counter` |
| 模型无 egress grant | unit pass | `summary_grant_required` |
| 审计无原文秘密 | unit pass | `test_audit_redacts_query_text` |
| §20.2 真实修复任务 | partial | 离线夹具 `samples/d14` + `test_d14_vertical_sample`；完整 D10 放行仍 deferred |
| 队列 retrieval intent | code | `RETRIEVAL_INTENTS` → collaboration_operation → `retrieval.worker` |
| PG 表写入 | integration skip/pass | `test_d14_retrieval_persistence`（需 `AGENTFORGE_TEST_DATABASE_URL` + 0020） |

## 命令

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit/test_d14_fault_matrix.py -q
```
