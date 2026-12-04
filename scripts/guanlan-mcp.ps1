# 观澜本地 MCP Server（只读，stdio）。供 Claude/Cursor 等 MCP 客户端拉起。
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
$py = Join-Path (Get-Location) ".venv\Scripts\python.exe"
if (Test-Path $py) { & $py -m app.mcp_server } else { python -m app.mcp_server }
