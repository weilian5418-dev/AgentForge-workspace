"""Fixed FastMCP Streamable HTTP fixture for D16 (hash_text only).

Run:
  uv run python samples/d16/hash_server.py

Listens on 127.0.0.1:18761 /mcp — loopback test policy required to call it.
"""

from __future__ import annotations

import hashlib

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("review-hash-service")


@mcp.tool(
    name="hash_text",
    description="Return UTF-8 byte length and SHA-256 for a short text.",
)
def hash_text(text: str) -> dict[str, int | str]:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if len(text) > 256:
        raise ValueError("text exceeds maxLength 256")
    raw = text.encode("utf-8")
    return {
        "byteLength": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


if __name__ == "__main__":
    # Explicit host/port for the D16 sample endpoint in the plan.
    mcp.settings.host = "127.0.0.1"
    mcp.settings.port = 18761
    mcp.settings.streamable_http_path = "/mcp"
    mcp.run(transport="streamable-http")
