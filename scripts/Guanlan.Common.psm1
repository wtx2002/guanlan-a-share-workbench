# 观澜脚本公共模块（Windows PowerShell 5.1+）：dev.ps1 / check.ps1 共用。
# 职责：环境自检、带进度的命令执行、按锁文件哈希跳过重复安装/构建、
# PyPI 国内镜像参数解析。不要在这里放业务逻辑。
$ErrorActionPreference = "Stop"

# 本模块位于 scripts\ 下，项目根是其父目录。
$script:Root = Split-Path -Parent $PSScriptRoot
# 清华 PyPI 镜像（-UseChinaMirror 时使用）
$script:ChinaPipIndex = "https://pypi.tuna.tsinghua.edu.cn/simple"

function Get-GuanlanRoot {
    return $script:Root
}

function Stop-GuanlanWithError([string]$Message) {
    Write-Host "[错误] $Message" -ForegroundColor Red
    exit 1
}

function Assert-GuanlanCommand([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Stop-GuanlanWithError "未找到 $Name。$Hint"
    }
}

function Assert-GuanlanPython {
    Assert-GuanlanCommand "python" "请安装 Python 3.11+ 并勾选 Add to PATH：https://www.python.org/downloads/"
    $ver = (& python --version 2>&1) -join " "
    if ($ver -notmatch "Python (\d+)\.(\d+)") {
        Stop-GuanlanWithError "无法识别 Python 版本：$ver"
    }
    $major = [int]$Matches[1]; $minor = [int]$Matches[2]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
        Stop-GuanlanWithError "需要 Python 3.11+，当前 $ver"
    }
    Write-Host "Python: $ver"
}

function Assert-GuanlanNode {
    Assert-GuanlanCommand "node" "请安装 Node.js 20+：https://nodejs.org/"
    Assert-GuanlanCommand "npm" "npm 应随 Node.js 一起安装，请重装 Node.js 20+。"
    $ver = (& node --version) -join " "
    if ($ver -notmatch "v(\d+)\.(\d+)\.") {
        Stop-GuanlanWithError "无法识别 Node 版本：$ver"
    }
    $major = [int]$Matches[1]; $minor = [int]$Matches[2]
    if ($major -lt 20) {
        Stop-GuanlanWithError "需要 Node.js 20+，当前 $ver"
    }
    if ($major -eq 20 -and $minor -lt 19) {
        # jsdom/eslint 当前版本要求 Node ^20.19.0 || ^22.13.0 || >=24
        Write-Host "[提示] 当前 Node $ver 低于 20.19，前端测试/lint 依赖可能装不上，建议升级 Node 20.19+ 或 22+。" -ForegroundColor Yellow
    }
    Write-Host "Node: $ver / npm: $(& npm --version)"
}

function Assert-GuanlanPortFree([int]$Port) {
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new(
            [System.Net.IPAddress]::Parse("127.0.0.1"), $Port)
        $listener.Start()
    } catch {
        Stop-GuanlanWithError "127.0.0.1:$Port 已被占用（可能已有观澜在运行）。请先关闭占用进程再重试。"
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

# 执行原生命令：显示步骤与用时，输出直通终端（不静默），失败即停。
function Invoke-GuanlanNative {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [string]$WorkingDirectory = "",
        [string]$FailureHint = ""
    )
    Write-Host "== $Label =="
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $code = 0
    if ($WorkingDirectory) { Push-Location $WorkingDirectory }
    try {
        $global:LASTEXITCODE = 0
        & $FilePath @ArgumentList
        $code = $LASTEXITCODE
    } finally {
        if ($WorkingDirectory) { Pop-Location }
        $sw.Stop()
    }
    if ($code -ne 0) {
        $msg = "$Label 失败（退出码 $code），请看上方输出。"
        if ($FailureHint) { $msg = "$msg $FailureHint" }
        Stop-GuanlanWithError $msg
    }
    Write-Host ("   完成，用时 {0:N1} 秒" -f $sw.Elapsed.TotalSeconds)
}

# 解析 PyPI 源：显式 -PipIndexUrl > 环境变量 GUANLAN_PIP_INDEX_URL >
# -UseChinaMirror（清华源）> 官方默认（返回空字符串）。
function Resolve-GuanlanPipIndex {
    param(
        [string]$PipIndexUrl = "",
        [switch]$UseChinaMirror
    )
    if (-not [string]::IsNullOrWhiteSpace($PipIndexUrl)) { return $PipIndexUrl }
    if (-not [string]::IsNullOrWhiteSpace($env:GUANLAN_PIP_INDEX_URL)) {
        return $env:GUANLAN_PIP_INDEX_URL
    }
    if ($UseChinaMirror) { return $script:ChinaPipIndex }
    return ""
}

# 解析 npm registry：显式参数 > 环境变量 GUANLAN_NPM_REGISTRY > 默认。
function Resolve-GuanlanNpmRegistry {
    param([string]$RegistryUrl = "")
    if (-not [string]::IsNullOrWhiteSpace($RegistryUrl)) { return $RegistryUrl }
    if (-not [string]::IsNullOrWhiteSpace($env:GUANLAN_NPM_REGISTRY)) {
        return $env:GUANLAN_NPM_REGISTRY
    }
    return ""
}

function Get-GuanlanStampName([string]$LockFile) {
    return ".guanlan-" + [System.IO.Path]::GetFileName($LockFile) + ".sha256"
}

function Get-GuanlanFileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

# 建 venv（如缺）并按锁文件安装后端依赖；锁文件哈希与上次成功安装的
# 戳记一致且核心模块可导入时跳过 pip install（秒级启动）。
# AlsoSatisfiesLockFiles：本锁是其超集时（如 dev 锁含运行时锁全部
# 同版本包），一并写那些锁的戳记，避免 dev.ps1 重复安装。
function Install-GuanlanBackendDeps {
    param(
        [Parameter(Mandatory = $true)][string]$LockFile,
        [Parameter(Mandatory = $true)][string]$ImportCheck,
        [string]$PipIndexUrl = "",
        [switch]$ForceInstall,
        [string[]]$AlsoSatisfiesLockFiles = @()
    )
    $lockPath = Join-Path $script:Root $LockFile
    if (-not (Test-Path -LiteralPath $lockPath)) {
        Stop-GuanlanWithError "找不到 $LockFile，请在项目根目录运行本脚本。"
    }
    $venvPython = Join-Path $script:Root "backend\.venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Invoke-GuanlanNative -Label "创建 Python 虚拟环境" -FilePath "python" `
            -ArgumentList @("-m", "venv", (Join-Path $script:Root "backend\.venv"))
    }
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Stop-GuanlanWithError "虚拟环境创建后仍找不到 backend\.venv\Scripts\python.exe，请删除 backend\.venv 后重试。"
    }

    $hash = Get-GuanlanFileSha256 $lockPath
    $stampPath = Join-Path $script:Root ("backend\.venv\" + (Get-GuanlanStampName $LockFile))
    if (-not $ForceInstall -and (Test-Path -LiteralPath $stampPath)) {
        $stamp = (Get-Content -LiteralPath $stampPath -Raw).Trim()
        if ($stamp -eq $hash) {
            $global:LASTEXITCODE = 0
            # PS 5.1 下原生命令 stderr 重定向 + ErrorActionPreference=Stop
            # 会抛 NativeCommandError，这里临时降为 Continue 只看退出码。
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try { & $venvPython -c $ImportCheck 2>$null }
            finally { $ErrorActionPreference = $prevEap }
            if ($LASTEXITCODE -eq 0) {
                Write-Host "[跳过] 后端依赖未变（$LockFile 哈希一致），跳过 pip install。强制重装加 -ForceInstall。"
                return
            }
            Write-Host "[提示] 锁文件未变但核心模块导入失败，重新安装后端依赖。" -ForegroundColor Yellow
        }
    }

    if ([string]::IsNullOrWhiteSpace($PipIndexUrl)) {
        Write-Host "PyPI 源：官方（默认）。首次安装含 pandas/numpy 较慢；若长时间无进度，可 Ctrl+C 后加 -UseChinaMirror 重跑（清华源），或用 -PipIndexUrl 指定其它镜像。"
        $hint = "若是网络超时/过慢，可加 -UseChinaMirror（清华源）或 -PipIndexUrl <镜像地址> 重跑。"
    } else {
        Write-Host "PyPI 源：$PipIndexUrl"
        $hint = ""
    }
    # 不加 -q：pip 进度直通终端；--timeout/--retries 让慢源尽快报错而非假死。
    $pipArgs = @("-m", "pip", "install", "--progress-bar", "on",
        "--disable-pip-version-check", "--timeout", "20", "--retries", "3",
        "-r", $lockPath)
    if (-not [string]::IsNullOrWhiteSpace($PipIndexUrl)) {
        $pipArgs += @("--index-url", $PipIndexUrl)
    }
    Invoke-GuanlanNative -Label "安装后端依赖 ($LockFile)" -FilePath $venvPython `
        -ArgumentList $pipArgs -FailureHint $hint

    Set-Content -LiteralPath $stampPath -Value $hash -Encoding ASCII
    foreach ($other in $AlsoSatisfiesLockFiles) {
        $otherPath = Join-Path $script:Root $other
        if (Test-Path -LiteralPath $otherPath) {
            $otherStamp = Join-Path $script:Root ("backend\.venv\" + (Get-GuanlanStampName $other))
            Set-Content -LiteralPath $otherStamp `
                -Value (Get-GuanlanFileSha256 $otherPath) -Encoding ASCII
        }
    }
}

# 按 package-lock.json 哈希跳过前端依赖安装；锁变了走 npm ci 精确还原。
function Install-GuanlanFrontendDeps {
    param(
        [string]$RegistryUrl = "",
        [switch]$ForceInstall
    )
    $frontendDir = Join-Path $script:Root "frontend"
    $lockPath = Join-Path $frontendDir "package-lock.json"
    $hashSource = $lockPath
    if (-not (Test-Path -LiteralPath $hashSource)) {
        $hashSource = Join-Path $frontendDir "package.json"
    }
    if (-not (Test-Path -LiteralPath $hashSource)) {
        Stop-GuanlanWithError "找不到 frontend\package.json，请在项目根目录运行本脚本。"
    }
    $hash = Get-GuanlanFileSha256 $hashSource
    $stampPath = Join-Path $frontendDir "node_modules\.guanlan-package-lock.sha256"
    if (-not $ForceInstall -and (Test-Path -LiteralPath $stampPath)) {
        $stamp = (Get-Content -LiteralPath $stampPath -Raw).Trim()
        if ($stamp -eq $hash) {
            Write-Host "[跳过] 前端依赖未变（package-lock.json 哈希一致），跳过 npm 安装。强制重装加 -ForceInstall。"
            return
        }
    }
    $npmArgs = @()
    if (Test-Path -LiteralPath $lockPath) {
        $npmArgs += "ci"
    } else {
        $npmArgs += "install"
    }
    if (-not [string]::IsNullOrWhiteSpace($RegistryUrl)) {
        $npmArgs += @("--registry", $RegistryUrl)
        Write-Host "npm registry：$RegistryUrl"
    } else {
        Write-Host "npm registry：官方（默认）。若下载很慢，可用 -NpmRegistryUrl 指定国内镜像重跑。"
    }
    Invoke-GuanlanNative -Label "安装前端依赖（npm $($npmArgs[0])，首次较慢）" `
        -FilePath "npm" -ArgumentList $npmArgs -WorkingDirectory $frontendDir
    Set-Content -LiteralPath $stampPath -Value $hash -Encoding ASCII
}

# 前端构建输入（源码 + 配置 + 锁文件）的组合哈希；未变且 dist 存在时
# 跳过重复全量 build。注意：只改后端代码不会触发前端重建，这是预期。
function Get-GuanlanFrontendBuildHash {
    $frontendDir = Join-Path $script:Root "frontend"
    $files = @()
    foreach ($name in @("package.json", "package-lock.json", "index.html",
            "vite.config.ts", "tsconfig.json")) {
        $p = Join-Path $frontendDir $name
        if (Test-Path -LiteralPath $p) { $files += Get-Item -LiteralPath $p }
    }
    foreach ($dirName in @("src", "public")) {
        $dir = Join-Path $frontendDir $dirName
        if (Test-Path -LiteralPath $dir) {
            $files += Get-ChildItem -LiteralPath $dir -Recurse -File
        }
    }
    $lines = foreach ($f in ($files | Sort-Object FullName)) {
        $rel = $f.FullName.Substring($script:Root.Length).TrimStart("\")
        "$rel`:$(Get-GuanlanFileSha256 $f.FullName)"
    }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n"))
        $digest = $sha.ComputeHash($bytes)
    } finally {
        $sha.Dispose()
    }
    return ([System.BitConverter]::ToString($digest)).Replace("-", "")
}

function Invoke-GuanlanFrontendBuild {
    param([switch]$ForceBuild)
    $frontendDir = Join-Path $script:Root "frontend"
    $stampPath = Join-Path $frontendDir ".guanlan-build.sha256"
    $distIndex = Join-Path $frontendDir "dist\index.html"
    $hash = Get-GuanlanFrontendBuildHash
    if (-not $ForceBuild -and (Test-Path -LiteralPath $distIndex) -and
        (Test-Path -LiteralPath $stampPath)) {
        $stamp = (Get-Content -LiteralPath $stampPath -Raw).Trim()
        if ($stamp -eq $hash) {
            Write-Host "[跳过] 前端源码/配置未变且 dist 已存在，跳过前端 build。强制重建加 -ForceBuild。"
            return
        }
    }
    Invoke-GuanlanNative -Label "构建前端（tsc + vite build）" -FilePath "npm" `
        -ArgumentList @("run", "build") -WorkingDirectory $frontendDir
    Set-Content -LiteralPath $stampPath -Value $hash -Encoding ASCII
}

Export-ModuleMember -Function @(
    "Get-GuanlanRoot",
    "Stop-GuanlanWithError",
    "Assert-GuanlanCommand",
    "Assert-GuanlanPython",
    "Assert-GuanlanNode",
    "Assert-GuanlanPortFree",
    "Invoke-GuanlanNative",
    "Resolve-GuanlanPipIndex",
    "Resolve-GuanlanNpmRegistry",
    "Install-GuanlanBackendDeps",
    "Install-GuanlanFrontendDeps",
    "Invoke-GuanlanFrontendBuild"
)
