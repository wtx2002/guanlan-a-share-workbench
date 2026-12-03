# 观澜检查脚本：ruff + 后端测试 + eslint + tsc + 前端测试 + 前端构建
# （Windows PowerShell 5.1+）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\check.ps1
# 常用参数：
#   -UseChinaMirror          PyPI 走清华源（官方源慢/超时时用）
#   -PipIndexUrl <url>       指定其它 PyPI 镜像（或设环境变量 GUANLAN_PIP_INDEX_URL）
#   -NpmRegistryUrl <url>    指定 npm registry（或设 GUANLAN_NPM_REGISTRY）
#   -ForceInstall            忽略哈希戳记，强制重装前后端依赖
#   -ForceBuild              忽略哈希戳记，强制重建前端（默认源码未变时
#                            跳过 vite build，但 tsc 类型检查每次都跑）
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

$pipIndex = Resolve-GuanlanPipIndex -PipIndexUrl $PipIndexUrl -UseChinaMirror:$UseChinaMirror
# dev 锁是运行时锁的超集（同版本），一并写运行时锁戳记，
# 之后 dev.ps1 不会重复 pip install。
Install-GuanlanBackendDeps -LockFile "backend\requirements-dev.lock" `
    -ImportCheck "import fastapi,pytest,httpx,ruff" `
    -PipIndexUrl $pipIndex -ForceInstall:$ForceInstall `
    -AlsoSatisfiesLockFiles @("backend\requirements.lock")

$venvPython = Join-Path $Root "backend\.venv\Scripts\python.exe"
$backendDir = Join-Path $Root "backend"
Invoke-GuanlanNative -Label "后端 lint（ruff）" -FilePath $venvPython `
    -ArgumentList @("-m", "ruff", "check", "app", "tests", "migrations") `
    -WorkingDirectory $backendDir
Invoke-GuanlanNative -Label "后端测试（pytest）" -FilePath $venvPython `
    -ArgumentList @("-m", "pytest", "-q") -WorkingDirectory $backendDir

$npmRegistry = Resolve-GuanlanNpmRegistry -RegistryUrl $NpmRegistryUrl
Install-GuanlanFrontendDeps -RegistryUrl $npmRegistry -ForceInstall:$ForceInstall

$frontendDir = Join-Path $Root "frontend"
Invoke-GuanlanNative -Label "前端 lint（eslint）" -FilePath "npm" `
    -ArgumentList @("run", "lint") -WorkingDirectory $frontendDir
Invoke-GuanlanNative -Label "前端类型检查（tsc）" -FilePath "npm" `
    -ArgumentList @("run", "typecheck") -WorkingDirectory $frontendDir
Invoke-GuanlanNative -Label "前端测试（vitest + jsdom）" -FilePath "npm" `
    -ArgumentList @("test") -WorkingDirectory $frontendDir
Invoke-GuanlanFrontendBuild -ForceBuild:$ForceBuild

Write-Host "全部检查通过（ruff + 后端测试 + eslint + tsc + 前端测试 + 前端构建）"
