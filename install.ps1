#Requires -Version 5.1
<#
.SYNOPSIS
    One-line installer for agy-quota-schedule Antigravity Plugin on Windows.
.EXAMPLE
    irm https://raw.githubusercontent.com/<user>/<repo>/main/install.ps1 | iex
    $env:AGY_QUOTA_REPO="yourname/agy-quota-schedule"; irm https://raw.githubusercontent.com/yourname/agy-quota-schedule/main/install.ps1 | iex
#>
param(
    [string]$Repo   = $(if ($env:AGY_QUOTA_REPO)   { $env:AGY_QUOTA_REPO }   else { "Ky1eYang/agy-quota-schedule" }),
    [string]$Branch = $(if ($env:AGY_QUOTA_BRANCH) { $env:AGY_QUOTA_BRANCH } else { "main" }),
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$PluginName   = "agy-quota-schedule"
$GeminiRoot   = Join-Path $env:USERPROFILE ".gemini"
$PluginDir    = Join-Path $GeminiRoot "config\plugins\$PluginName"
$SettingsPath = Join-Path $GeminiRoot "antigravity-cli\settings.json"

function Resolve-PythonCommand {
    foreach ($candidate in @("python", "python3", "py")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) {
            try {
                if ($candidate -eq "py") {
                    $ver = & py -3 -c "import sys; print(sys.version_info.major)" 2>$null
                    if ($ver -eq "3") { return "py -3" }
                } else {
                    $ver = & $candidate -c "import sys; print(sys.version_info.major)" 2>$null
                    if ($ver -eq "3") { return $candidate }
                }
            } catch {}
        }
    }
    throw "未检测到 Python 3，请先安装 Python 3 并加入 PATH 后重试。"
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8)
}

function Get-SpaceFreePath {
    param([string]$Path)
    if ($Path -notmatch '\s') { return $Path }
    try {
        $fso = New-Object -ComObject Scripting.FileSystemObject
        if (Test-Path $Path -PathType Leaf) {
            return $fso.GetFile($Path).ShortPath
        } elseif (Test-Path $Path -PathType Container) {
            return $fso.GetFolder($Path).ShortPath
        }
    } catch {}
    return $Path
}

if ($Uninstall) {
    if (Test-Path $PluginDir) {
        Remove-Item -Recurse -Force $PluginDir
        Write-Host "[OK] 已删除插件目录: $PluginDir" -ForegroundColor Green
    }
    if (Test-Path $SettingsPath) {
        $cfg = Get-Content $SettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.PSObject.Properties.Name -contains "statusLine" -and $cfg.statusLine.command -like "*quota_gate.py*") {
            $cfg.PSObject.Properties.Remove("statusLine")
            Write-Utf8NoBom -Path $SettingsPath -Content ($cfg | ConvertTo-Json -Depth 10)
            Write-Host "[OK] 已从 settings.json 移除 statusLine 探针" -ForegroundColor Green
        }
    }
    Write-Host "卸载完成，请重启 agy。" -ForegroundColor Cyan
    exit 0
}

$PyCmd = Resolve-PythonCommand
Write-Host "[1/4] 检测到 Python 3 命令: $PyCmd" -ForegroundColor Cyan

$LocalRoot = $null
if ($PSScriptRoot) {
    $bundledLocal = Join-Path $PSScriptRoot "src\kagy_toolbox\plugins\agy-quota-schedule"
    if (Test-Path (Join-Path $bundledLocal "plugin.json")) {
        $LocalRoot = $bundledLocal
    } elseif (Test-Path (Join-Path $PSScriptRoot "plugin.json")) {
        $LocalRoot = $PSScriptRoot
    }
}

New-Item -ItemType Directory -Path $PluginDir -Force | Out-Null

if ($LocalRoot) {
    Write-Host "[2/4] 从本地仓库复制插件文件 -> $PluginDir" -ForegroundColor Cyan
    foreach ($item in @("plugin.json", "hooks.json", "README.md", "scripts", "skills")) {
        $src = Join-Path $LocalRoot $item
        if (Test-Path $src) {
            Copy-Item -Path $src -Destination $PluginDir -Recurse -Force
        }
    }
} else {
    Write-Host "[2/4] 从 GitHub 下载 $Repo ($Branch)..." -ForegroundColor Cyan
    $TmpZip = Join-Path $env:TEMP "$PluginName-$PID.zip"
    $TmpDir = Join-Path $env:TEMP "$PluginName-$PID"
    try {
        $ZipUrl = "https://github.com/$Repo/archive/refs/heads/$Branch.zip"
        Invoke-WebRequest -Uri $ZipUrl -OutFile $TmpZip -UseBasicParsing
        Expand-Archive -Path $TmpZip -DestinationPath $TmpDir -Force
        $Extracted = Get-ChildItem -Path $TmpDir -Directory | Select-Object -First 1
        $SourceRoot = Join-Path $Extracted.FullName "src\kagy_toolbox\plugins\agy-quota-schedule"
        if (-not (Test-Path (Join-Path $SourceRoot "plugin.json"))) {
            $SourceRoot = $Extracted.FullName
        }
        foreach ($item in @("plugin.json", "hooks.json", "README.md", "scripts", "skills")) {
            $src = Join-Path $SourceRoot $item
            if (Test-Path $src) {
                Copy-Item -Path $src -Destination $PluginDir -Recurse -Force
            }
        }
    } finally {
        if (Test-Path $TmpZip) { Remove-Item $TmpZip -Force -ErrorAction SilentlyContinue }
        if (Test-Path $TmpDir) { Remove-Item $TmpDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# Hooks always execute with cwd = plugin root; use relative path to avoid Windows cmd /c quote bugs
$ScriptPath     = Join-Path $PluginDir "scripts\quota_gate.py"
$SafeScriptPath = Get-SpaceFreePath -Path $ScriptPath
$HooksPath      = Join-Path $PluginDir "hooks.json"

$HooksObj = @{
    "agy-quota-schedule" = @{
        enabled = $true
        PreInvocation = @(
            @{ type = "command"; command = "$PyCmd scripts/quota_gate.py pre-invocation"; timeout = 5 }
        )
        PreToolUse = @(
            @{
                matcher = "schedule|run_command|edit_file|write_file|invoke_subagent|run_workflow|mcp_.*apply_edits|mcp_.*run_checks"
                hooks   = @(
                    @{ type = "command"; command = "$PyCmd scripts/quota_gate.py pre-tool-use"; timeout = 5 }
                )
            }
        )
        PostToolUse = @(
            @{
                matcher = "schedule"
                hooks   = @(
                    @{ type = "command"; command = "$PyCmd scripts/quota_gate.py post-tool-use"; timeout = 5 }
                )
            }
        )
        Stop = @(
            @{ type = "command"; command = "$PyCmd scripts/quota_gate.py stop"; timeout = 5 }
        )
    }
}
Write-Utf8NoBom -Path $HooksPath -Content ($HooksObj | ConvertTo-Json -Depth 10)
Write-Host "[3/4] 已生成 hooks.json: $HooksPath" -ForegroundColor Green

# Configure statusLine probe in ~/.gemini/antigravity-cli/settings.json
# Note: Antigravity statusline_runner passes quotes literally on Windows, so keep the path unquoted.
if ($SafeScriptPath -match '\s') {
    Write-Warning "路径包含空格且无法转换为 8.3 短路径: $SafeScriptPath，statusLine 可能无法正常启动。"
}
$StatusCmd = "$PyCmd $SafeScriptPath statusline"
$SettingsObj = $null
if (Test-Path $SettingsPath) {
    $rawSettings = Get-Content $SettingsPath -Raw -Encoding UTF8
    if ($rawSettings -and $rawSettings.Trim()) {
        $SettingsObj = $rawSettings | ConvertFrom-Json
    }
}
if (-not $SettingsObj) {
    $SettingsObj = [PSCustomObject]@{}
}

$HasCustomStatusLine = ($SettingsObj.PSObject.Properties.Name -contains "statusLine") `
    -and $SettingsObj.statusLine.command `
    -and ($SettingsObj.statusLine.command -notlike "*quota_gate.py*")

if ($HasCustomStatusLine) {
    Write-Host "[4/4] 检测到你已有自定义 statusLine ($($SettingsObj.statusLine.command))，未覆盖 settings.json。" -ForegroundColor Yellow
    Write-Host "      请将 stdin 顺带转发给: $StatusCmd" -ForegroundColor Yellow
} else {
    $StatusLineCfg = [PSCustomObject]@{
        type               = "command"
        command            = $StatusCmd
        enabled            = $true
        stack_with_default = $true
    }
    if ($SettingsObj.PSObject.Properties.Name -contains "statusLine") {
        $SettingsObj.statusLine = $StatusLineCfg
    } else {
        $SettingsObj | Add-Member -NotePropertyName "statusLine" -NotePropertyValue $StatusLineCfg
    }
    Write-Utf8NoBom -Path $SettingsPath -Content ($SettingsObj | ConvertTo-Json -Depth 10)
    Write-Host "[4/4] 已配置 statusLine 探针到: $SettingsPath" -ForegroundColor Green
}

Write-Host ""
Write-Host "安装完成！重启 Antigravity Desktop / agy CLI 后即可生效（Desktop 自动启用 429 冷却守卫，CLI 额外启用 statusLine 主动监测）。" -ForegroundColor Green
