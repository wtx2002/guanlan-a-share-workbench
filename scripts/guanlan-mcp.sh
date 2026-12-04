#!/usr/bin/env bash
# 观澜本地 MCP Server（只读，stdio）。供 Claude/Cursor 等 MCP 客户端拉起。
set -euo pipefail
cd "$(dirname "$0")/../backend"
if [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python -m app.mcp_server
fi
exec python3 -m app.mcp_server
