#Requires -Version 5.1
<#
Plain local installation (SPLIT-LOCAL-3): no activation, no signing keys, no
host broker authorization. Installs the Core package editable from this repo
checkout and explains how WorkBuddy finds the plugin files.
#>
param(
  [string]$Python = 'python',
  [string]$TargetPluginRoot
)
$ErrorActionPreference='Stop'
$Root=(Get-Item (Split-Path $PSCommandPath -Parent)).FullName

& $Python -m pip install -e $Root
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}

$PluginRoot = if($TargetPluginRoot){$TargetPluginRoot}else{$Root}
Write-Host "Core package installed editable from: $Root"
Write-Host "Plugin files (plugin.json, commands/, agents/, skills/) live in: $PluginRoot"
if(-not $TargetPluginRoot){
  Write-Host 'WorkBuddy 默认按插件根解析本仓库；如需显式指定，设置 WORKBUDDY_PLUGIN_ROOT / LH_WORKBUDDY_PLUGIN_ROOT 为上述目录（绝对路径）。'
}
Write-Host '状态根默认 ~/.workbuddy/state/legal-harness（可用 LH_LEGAL_STATE_ROOT 覆盖）；个人模板根 LH_WORD_TEMPLATE_ROOT 可选。'
