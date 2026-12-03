# 观澜检查脚本：后端测试 + 前端测试 + 前端构建（Windows PowerShell 5.1+）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\check.ps1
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
Ensure-Venv "backend\requirements-dev.txt"

Write-Host "== 后端测试 =="
Push-Location backend
try {
    & .venv\Scripts\python.exe -m pytest -q
    if ($LASTEXITCODE -ne 0) { Fail "后端测试失败（退出码 $LASTEXITCODE）" }
} finally { Pop-Location }

Push-Location frontend
try {
    if (-not (Test-Path "node_modules")) {
        npm install
        if ($LASTEXITCODE -ne 0) { Fail "npm install 失败（退出码 $LASTEXITCODE）" }
    }
    Write-Host "== 前端测试 =="
    npm test
    if ($LASTEXITCODE -ne 0) { Fail "前端测试失败（退出码 $LASTEXITCODE）" }
    Write-Host "== 前端构建 =="
    npm run build
    if ($LASTEXITCODE -ne 0) { Fail "前端构建失败（退出码 $LASTEXITCODE）" }
} finally { Pop-Location }
Write-Host "全部检查通过（后端测试 + 前端测试 + 前端构建）"
