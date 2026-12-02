# D14 纵向样本（§20.2 迷你夹具）

受控示例，**不含真实密钥**。`fake-secret.env` 仅用于验证平台 exclude，内容为假占位符。

## 角色 scope

| 角色 | 可读 |
| --- | --- |
| developer | `src/`、`README.md` |
| tester | `src/api.py`（接口）、`tests/`、`README.md` |

开发者不可把 `fake-secret.env` 索引进公开结果；测试角色也不应看到该文件。

## 离线演练

```powershell
.\.venv\Scripts\python.exe -m agentforge retrieval exclude-check tests/fixtures/retrieval/fake-secret.env --json
.\.venv\Scripts\python.exe -m agentforge retrieval symbols tests/fixtures/retrieval/src/api.py --json
.\.venv\Scripts\python.exe -m agentforge retrieval search-paths --query api.py --path src/api.py --path src/service.py --scope "dir:src/" --json
```
