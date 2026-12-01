#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Install', 'Doctor', 'Upgrade', 'Uninstall')]
    [string]$Mode,
    [string]$InstallHome = (Split-Path -Parent $PSScriptRoot),
    [string]$SkillTarget = (Join-Path $env:USERPROFILE '.codex\skills\teamdesk'),
    [switch]$SkipUserEnv
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$tag = 'TeamDesk Skill'
$homePath = [IO.Path]::GetFullPath($InstallHome)
$target = [IO.Path]::GetFullPath($SkillTarget)
$source = Join-Path $homePath 'skills\teamdesk'
$manifestPath = Join-Path $target '.teamdesk-install.json'
$variables = 'TEAMDESK_HOME'

function Assert-OrdinaryPath([string]$Path) {
    $cursor = $Path
    while ($cursor) {
        $item = Get-Item -LiteralPath $cursor -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "安装路径含重解析点 $cursor"
        }
        $cursor = Split-Path -Parent -Path $cursor
    }
}

function Safe-Child([string]$Base, [string]$Relative) {
    if ($Relative -notmatch '^[^\\/:]+(?:[\\/][^\\/:]+)*$' -or
        ($Relative -split '[\\/]') -contains '.' -or ($Relative -split '[\\/]') -contains '..') {
        throw "安装文件路径无效 $Relative"
    }
    $child = [IO.Path]::GetFullPath((Join-Path $Base $Relative))
    if (!$child.StartsWith($Base.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "安装文件超出目标 $Relative"
    }
    Assert-OrdinaryPath $child
    return $child
}

function Get-Digest([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    }
    return $null
}

if ($source -eq $target) { throw 'Skill 目标必须独立于源码目录' }
Assert-OrdinaryPath $target
Assert-OrdinaryPath $manifestPath
$previous = @{}
$manifest = $null
if (Test-Path -LiteralPath $manifestPath -PathType Leaf) {
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($manifest.owner -ne $tag -or $manifest.version -ne 1) { throw '现有安装记录无法识别' }
    foreach ($item in $manifest.files.PSObject.Properties) {
        [void](Safe-Child $target $item.Name)
        if ($item.Value -notmatch '^[0-9A-F]{64}$') { throw '安装记录的哈希无效' }
        $previous[$item.Name] = $item.Value
    }
}

$userValue = if (!$SkipUserEnv) {[Environment]::GetEnvironmentVariable($variables,'User')}
if ($Mode -ne 'Uninstall') {
    Assert-OrdinaryPath $source
    foreach ($name in 'team.py','server.py') {
        if (!(Test-Path -LiteralPath (Join-Path $homePath $name) -PathType Leaf)) { throw "缺少入口 $name" }
    }
    if (!(Test-Path -LiteralPath (Join-Path $source 'SKILL.md') -PathType Leaf)) { throw '缺少 SKILL.md' }
}
if ($Mode -eq 'Doctor') {
    [pscustomobject]@{程序目录=$homePath; Skill目录=$target; 已登记=($null -ne $manifest); 用户入口=$userValue}
    return
}
if ($Mode -in ('Upgrade','Uninstall') -and !$manifest) { throw '没有可识别的本脚本安装记录' }
if ($Mode -eq 'Install' -and !$manifest -and (Test-Path -LiteralPath $target)) {
    if (!(Test-Path -LiteralPath $target -PathType Container) -or
        @(Get-ChildItem -LiteralPath $target -Force).Count) {
        throw '目标已有用户内容，请选择空目录或备份原 Skill 后另行安装'
    }
}

if ($Mode -eq 'Uninstall') {
    foreach ($name in $previous.Keys) {
        $dst = Safe-Child $target $name
        if ((Get-Digest $dst) -eq $previous[$name]) { Remove-Item -LiteralPath $dst }
    }
    if (!$SkipUserEnv -and $manifest.owns_env -and $userValue -eq $manifest.home) {
        [Environment]::SetEnvironmentVariable($variables,$null,'User')
    }
    Remove-Item -LiteralPath $manifestPath
    return
}

$writes = @{}
$managed = @{}
foreach ($name in $previous.Keys) { $managed[$name] = $previous[$name] }
foreach ($item in Get-ChildItem -LiteralPath $source -File -Recurse) {
    $name = $item.FullName.Substring($source.Length).TrimStart('\')
    $src = Safe-Child $source $name
    $dst = Safe-Child $target $name
    $digest = Get-Digest $src
    if (Test-Path -LiteralPath $dst) {
        $existing = Get-Digest $dst
        if (!$previous.ContainsKey($name) -or $existing -ne $previous[$name]) {
            Write-Warning "保留用户修改 $name"
            continue
        }
    }
    $writes[$name] = $src
    $managed[$name] = $digest
}
foreach ($name in $writes.Keys) {
    $dst = Safe-Child $target $name
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $dst))
    [IO.File]::Copy($writes[$name], $dst, $true)
}

$ownsEnv = $false
$envHome = $homePath
if ($SkipUserEnv) {
    if ($manifest) { $ownsEnv = $manifest.owns_env; $envHome = $manifest.home }
} elseif (!$userValue -or ($manifest -and $manifest.owns_env -and $userValue -eq $manifest.home)) {
    [Environment]::SetEnvironmentVariable($variables,$homePath,'User')
    $ownsEnv = $true
}
$newManifest = @{owner=$tag; version=1; files=$managed; owns_env=$ownsEnv; home=$envHome}
$newManifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
