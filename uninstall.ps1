#Requires -Version 5.1
<#
Plain local uninstall (SPLIT-LOCAL-3). Removes the editable Core package only.
External state — case roots, deliveries, sanitized bundles and personal
knowledge packs — is deliberately preserved; this script prints where they
live so the user can remove them consciously if desired.
#>
param(
  [string]$Python = 'python'
)
$ErrorActionPreference='Stop'

& $Python -m pip uninstall -y legal-harness-core
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}

$StateRoot = if($env:LH_LEGAL_STATE_ROOT){$env:LH_LEGAL_STATE_ROOT}else{Join-Path $HOME '.workbuddy\state\legal-harness'}
Write-Host 'Core package legal-harness-core uninstalled.'
Write-Host '保留（未删除）外部状态与个人数据：'
Write-Host "  - 案件状态根: $StateRoot"
$MaterialRoot = if($env:LH_LEGAL_MATERIAL_ROOT){$env:LH_LEGAL_MATERIAL_ROOT}else{'(未配置 LH_LEGAL_MATERIAL_ROOT)'}
$TemplateRoot = if($env:LH_WORD_TEMPLATE_ROOT){$env:LH_WORD_TEMPLATE_ROOT}else{'(未配置 LH_WORD_TEMPLATE_ROOT)'}
$KnowledgeRoot = if($env:LH_KNOWLEDGE_PROVIDER_ROOT){$env:LH_KNOWLEDGE_PROVIDER_ROOT}else{'(未配置 LH_KNOWLEDGE_PROVIDER_ROOT)'}
Write-Host "  - 材料根: $MaterialRoot"
Write-Host "  - 个人模板根: $TemplateRoot"
Write-Host "  - 知识库根: $KnowledgeRoot"
Write-Host '如确要删除，请按上述位置人工确认后处理。'
