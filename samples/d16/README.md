# D16 MCP sample — `hash_text`

Loopback FastMCP Streamable HTTP **协议测试夹具**（不是生产目标服务）。

- Endpoint: `http://127.0.0.1:18761/mcp`
- Tool: `hash_text` — UTF-8 byte length + SHA-256
- Config sample: `server-config.loopback.json`
- No secrets

```bash
uv run python samples/d16/hash_server.py
```

```powershell
uv run agentforge tools server-register --config samples/d16/server-config.loopback.json --json
uv run agentforge tools capabilities --json
```

登记时必须显式 `allowLoopback: true`。Stdio / OAuth 为 unsupported。正式验收分类见 `docs/acceptance/D16_真实服务调用证据_2026-11-14.md`。
