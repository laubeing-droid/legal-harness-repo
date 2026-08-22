#Requires -Version 5.1
param(
  [Parameter(Mandatory=$true)][string]$Envelope,
  [Parameter(Mandatory=$true)][string]$TrustKey,
  [Parameter(Mandatory=$true)][string]$Target,
  [Parameter(Mandatory=$true)][string]$Ledger,
  [Parameter(Mandatory=$true)][string]$Authorization,
  [Parameter(Mandatory=$true)][string]$AuthorizationSignature,
  [Parameter(Mandatory=$true)][string]$BrokerHostKey
)
$ErrorActionPreference='Stop'
$Root=(Get-Item (Split-Path $PSCommandPath -Parent)).FullName
& python -B (Join-Path $Root 'tools\release\installer_service.py') `
  --envelope $Envelope --trust-key $TrustKey --target $Target --ledger $Ledger `
  --authorization $Authorization --authorization-signature $AuthorizationSignature --host-key $BrokerHostKey
if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}
Write-Host 'Package tree installed by signed broker core. Official WorkBuddy registration remains target-build validation.'
