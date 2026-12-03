# 观澜一键启动（Windows PowerShell 5.1+）
# 用法：在项目根目录执行  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
# 可选环境变量：GUANLAN_FORCE_COLLECT=1 非交易时段调试采集；
# GUANLAN_LLM_* 见 README（默认关，无 key 走规则研报）。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Fail([string]$Message) {
    Write-Host "[错误] $Message" -ForegroundColor Red
    exit 1
}
function Require-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Fail "未找到 $Name。$Hint"
    }
}
function Invoke-Step([string]$Label, [scriptblock]$Body) {
    Write-Host "== $Label =="
    & $Body
    if ($LASTEXITCODE -ne 0) {
        Fail "$Label 失败（退出码 $LASTEXITCODE），请看上方输出。"
    }
}
function Check-Python {
    Require-Command "python" "请安装 Python 3.11+ 并勾选 Add to PATH：https://www.python.org/downloads/"
    $ver = (& python --version 2>&1) -join " "
    if ($ver -notmatch "Python (\d+)\.(\d+)") { Fail "无法识别 Python 版本：$ver" }
    $major = [int]$Matches[1]; $minor = [int]$Matches[2]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
        Fail "需要 Python 3.11+，当前 $ver"
    }
    Write-Host "Python: $ver"
}
function Check-Node {
    Require-Command "node" "请安装 Node.js 20+：https://nodejs.org/"
    Require-Command "npm" "npm 应随 Node.js 一起安装，请重装 Node.js 20+。"
    $ver = (& node --version) -join " "
    if ($ver -notmatch "v(\d+)\.") { Fail "无法识别 Node 版本：$ver" }
    if ([int]$Matches[1] -lt 20) { Fail "需要 Node.js 20+，当前 $ver" }
    Write-Host "Node: $ver / npm: $(& npm --version)"
}
function Ensure-Venv([string]$Requirements) {
    if (-not (Test-Path "backend\.venv\Scripts\python.exe")) {
        Invoke-Step "创建 Python 虚拟环境" { python -m venv backend\.venv }
    }
    if (-not (Test-Path "backend\.venv\Scripts\python.exe")) {
        Fail "虚拟环境创建后仍找不到 backend\.venv\Scripts\python.exe，请删除 backend\.venv 后重试。"
    }
    Invoke-Step "安装后端依赖 ($Requirements)" {
        & backend\.venv\Scripts\python.exe -m pip install -q -r $Requirements
    }
}

Check-Python
Check-Node
if (-not (Test-Path "backend\requirements.txt")) {
    Fail "找不到 backend\requirements.txt，请在项目根目录运行本脚本。"
}
if (-not (Test-Path "frontend\package.json")) {
    Fail "找不到 frontend\package.json，请在项目根目录运行本脚本。"
}

# 端口占用自检（避免 uvicorn 起不来才发现）
$listener = $null
try {
    $listener = [System.Net.Sockets.TcpListener]::new(
        [System.Net.IPAddress]::Parse("127.0.0.1"), 8000)
    $listener.Start()
} catch {
    Fail "127.0.0.1:8000 已被占用（可能已有观澜在运行）。请先关闭占用进程再重试。"
} finally {
    if ($listener) { $listener.Stop() }
}

if ($env:GUANLAN_LLM_ENABLED -eq "1" -and
    (-not $env:GUANLAN_LLM_API_KEY -or -not $env:GUANLAN_LLM_MODEL)) {
    Write-Host "[提示] GUANLAN_LLM_ENABLED=1 但缺 GUANLAN_LLM_API_KEY 或 GUANLAN_LLM_MODEL，研报将走本地规则引擎，不外发。" -ForegroundColor Yellow
}

Ensure-Venv "backend\requirements.txt"

if (-not (Test-Path "frontend\node_modules")) {
    Write-Host "== 安装前端依赖（首次较慢）=="
    Push-Location frontend
    try { npm install; if ($LASTEXITCODE -ne 0) { Fail "npm install 失败（退出码 $LASTEXITCODE）" } }
    finally { Pop-Location }
}
Write-Host "== 构建前端 =="
Push-Location frontend
try { npm run build; if ($LASTEXITCODE -ne 0) { Fail "前端构建失败（退出码 $LASTEXITCODE）" } }
finally { Pop-Location }

Write-Host "== 启动后端 http://127.0.0.1:8000 （Ctrl+C 停止）=="
Write-Host "多 worker 说明：默认单 worker；如手动加 --workers N，文件锁保证只有一个采集，其余只读（见 README）。"
Set-Location backend
& .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
if ($LASTEXITCODE -ne 0) { Fail "后端退出（退出码 $LASTEXITCODE），请看上方日志。" }
