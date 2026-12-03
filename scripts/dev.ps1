# 观澜一键启动（Windows PowerShell 5.1+）
# 用法：在项目根目录执行  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
# 常用参数：
#   -UseChinaMirror          PyPI 走清华源（官方源慢/超时时用）
#   -PipIndexUrl <url>       指定其它 PyPI 镜像（或设环境变量 GUANLAN_PIP_INDEX_URL）
#   -NpmRegistryUrl <url>    指定 npm registry（或设 GUANLAN_NPM_REGISTRY）
#   -ForceInstall            忽略哈希戳记，强制重装前后端依赖
#   -ForceBuild              忽略哈希戳记，强制重建前端
# 依赖/构建未变时按锁文件与源码哈希跳过安装和 build，秒级启动。
# 可选环境变量：GUANLAN_FORCE_COLLECT=1 非交易时段调试采集；
# GUANLAN_LLM_* 见 README（默认关，无 key 走规则研报）。
param(
    [string]$PipIndexUrl = "",
    [switch]$UseChinaMirror,
    [string]$NpmRegistryUrl = "",
    [switch]$ForceInstall,
    [switch]$ForceBuild
)
$ErrorActionPreference = "Stop"
Import-Module (Join-Path $PSScriptRoot "Guanlan.Common.psm1") -Force
$Root = Get-GuanlanRoot
Set-Location $Root

Assert-GuanlanPython
Assert-GuanlanNode
if (-not (Test-Path "backend\requirements.lock")) {
    Stop-GuanlanWithError "找不到 backend\requirements.lock，请在项目根目录运行本脚本。"
}
if (-not (Test-Path "frontend\package.json")) {
    Stop-GuanlanWithError "找不到 frontend\package.json，请在项目根目录运行本脚本。"
}

# 端口占用自检（避免 uvicorn 起不来才发现）
Assert-GuanlanPortFree 8000

if ($env:GUANLAN_LLM_ENABLED -eq "1" -and
    (-not $env:GUANLAN_LLM_API_KEY -or -not $env:GUANLAN_LLM_MODEL)) {
    Write-Host "[提示] GUANLAN_LLM_ENABLED=1 但缺 GUANLAN_LLM_API_KEY 或 GUANLAN_LLM_MODEL，研报将走本地规则引擎，不外发。" -ForegroundColor Yellow
}

$pipIndex = Resolve-GuanlanPipIndex -PipIndexUrl $PipIndexUrl -UseChinaMirror:$UseChinaMirror
Install-GuanlanBackendDeps -LockFile "backend\requirements.lock" `
    -ImportCheck "import fastapi,uvicorn,alembic,sqlalchemy,pypdf" `
    -PipIndexUrl $pipIndex -ForceInstall:$ForceInstall

$npmRegistry = Resolve-GuanlanNpmRegistry -RegistryUrl $NpmRegistryUrl
Install-GuanlanFrontendDeps -RegistryUrl $npmRegistry -ForceInstall:$ForceInstall
Invoke-GuanlanFrontendBuild -ForceBuild:$ForceBuild

Write-Host "== 启动后端 http://127.0.0.1:8000 （Ctrl+C 停止）=="
Write-Host "多 worker 说明：默认单 worker；如手动加 --workers N，文件锁保证只有一个采集，其余只读（见 README）。"
Set-Location backend
& .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
if ($LASTEXITCODE -ne 0) { Stop-GuanlanWithError "后端退出（退出码 $LASTEXITCODE），请看上方日志。" }
