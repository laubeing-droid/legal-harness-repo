#Requires -Version 5.1

param(
    [string]$RepoRoot = (Get-Item (Join-Path $PSScriptRoot '..\..')).FullName
)

$ErrorActionPreference = 'Stop'
$RepoRoot = [System.IO.Path]::GetFullPath($RepoRoot)
$Hooks = @(
    (Join-Path $RepoRoot '.githooks\pre-commit'),
    (Join-Path $RepoRoot '.githooks\pre-push')
)
foreach ($Hook in $Hooks) {
    if (-not (Test-Path -LiteralPath $Hook -PathType Leaf)) {
        throw "Tracked Git hook is missing: $Hook"
    }
}

& git -C $RepoRoot config --local core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) {
    throw 'Unable to configure core.hooksPath.'
}
$configured = (& git -C $RepoRoot config --local --get core.hooksPath).Trim()
if ($configured -ne '.githooks') {
    throw "Unexpected core.hooksPath: $configured"
}

[ordered]@{
    status = 'PASS'
    repo_root = $RepoRoot
    core_hooks_path = $configured
    hooks = $Hooks
} | ConvertTo-Json
