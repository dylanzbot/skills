[CmdletBinding()]
param(
    [ValidateSet("agents", "dsh-go")]
    [string]$Layout = "agents",
    [string]$Target = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$skillsDir = Join-Path $root "skills"

if (-not $Target) {
    if ($Layout -eq "dsh-go") {
        if ($env:DSH_HOME) {
            $Target = Join-Path $env:DSH_HOME "skills"
        } else {
            $Target = Join-Path $env:USERPROFILE ".dsh\skills"
        }
    } else {
        $Target = Join-Path $env:USERPROFILE ".agents\skills"
    }
}

New-Item -ItemType Directory -Path $Target -Force | Out-Null

Get-ChildItem -LiteralPath $skillsDir -Directory | ForEach-Object {
    $dest = Join-Path $Target $_.Name
    if (Test-Path -LiteralPath $dest) {
        if (-not $Force) {
            Write-Host "skip: $dest 已存在（加 -Force 覆盖）"
            return
        }
        Remove-Item -LiteralPath $dest -Recurse -Force
    }
    Copy-Item -LiteralPath $_.FullName -Destination $dest -Recurse
    Write-Host "installed: $dest"
}
