#Requires -Version 5.1
param([switch]$Targeted,[switch]$Full,[switch]$CheckEnv)

$ErrorActionPreference='Stop'
$RepoRoot=(Get-Item (Split-Path $PSCommandPath -Parent)).FullName
$PythonExe=(Get-Command python -ErrorAction Stop).Source
if (($Targeted -and $Full) -or ($CheckEnv -and ($Targeted -or $Full))) { Write-Host '[FAIL] choose one mode'; exit 2 }
if ($CheckEnv) { & $PythonExe -B (Join-Path $RepoRoot 'tools\verify\doctor.py'); exit $LASTEXITCODE }
if ($Targeted) { & $PythonExe -B (Join-Path $RepoRoot 'tools\verify\affected_checks.py'); exit $LASTEXITCODE }

$TempBase=[System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\')
$VerifyTemp=Join-Path $TempBase ("legal-harness-verify-"+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $VerifyTemp | Out-Null
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'; $env:TEMP=$VerifyTemp; $env:TMP=$VerifyTemp
$env:LH_LEGAL_STATE_ROOT=Join-Path $VerifyTemp 'state'
$Fail=0

Write-Host '[RUN] tools\verify\doctor.py'
& $PythonExe -B (Join-Path $RepoRoot 'tools\verify\doctor.py')
if($LASTEXITCODE -ne 0){$Fail++}

$RequiredPaths=@(
 'plugin.json','commands\legal-harness.md','skills\legal-harness\ENTRY_CONTRACT.md','skills\legal-harness\run_harness.py',
 'rules\manual-routing.yaml','rules\automation-retirement-policy.json','rules\contracts\contract-catalog.json',
 'rules\runtime-environment.json',
 'tools\workflow-tools\harness\public_entry.py','tools\workflow-tools\harness\application_service.py',
 'tools\workflow-tools\harness\matter_store.py','tools\workflow-tools\harness\manuals.py',
 'tools\workflow-tools\automation_retirement_guard.py','tools\observer\build_human_proposals.py',
'.githooks\pre-commit','.githooks\pre-push','.github\workflows\verify.yml'
)
foreach($relative in $RequiredPaths){if(-not(Test-Path -LiteralPath (Join-Path $RepoRoot $relative) -PathType Leaf)){Write-Host "[FAIL] required path: $relative"; $Fail++}}

$Validators=@(
 'tools\verify\verify-harness.py','tools\verify\verify-agent-frontmatter.py','tools\verify\verify-connectors.py',
 'tools\verify\verify-development-gates.py','tools\verify\verify-publication-sanitization.py',
 'tools\verify\verify-runtime-environment.py',
 'tools\verify\verify-benchmark-scenarios.py',
 'tools\verify\verify-s1-contracts.py','tools\verify\verify-s2-state-core.py',
 'tools\verify\verify-s3-host-boundary.py','tools\verify\verify-s4-providers.py',
 'tools\verify\verify-s5-manuals-observer.py','tools\verify\verify-s6-qc-finalization.py',
 'tools\verify\verify-s7-release.py','tools\verify\verify-s8-isolation.py',
 'tools\verify\verify-skill-asset-traceability.py',
 'tools\verify\verify-boundaries.py','tools\verify\verify-external-contracts.py'
)
foreach($relative in $Validators){Write-Host "[RUN] $relative"; & $PythonExe -B (Join-Path $RepoRoot $relative); if($LASTEXITCODE -ne 0){$Fail++}}

Write-Host '[RUN] tools\contracts\check_generated_clean.py'
& $PythonExe -B (Join-Path $RepoRoot 'tools\contracts\check_generated_clean.py')
if($LASTEXITCODE -ne 0){$Fail++}
Write-Host '[RUN] tools\replay\replay_all.py'
& $PythonExe -B (Join-Path $RepoRoot 'tools\replay\replay_all.py')
if($LASTEXITCODE -ne 0){$Fail++}
Write-Host '[RUN] tools\benchmark\behavior_ab.py'
& $PythonExe -B (Join-Path $RepoRoot 'tools\benchmark\behavior_ab.py')
if($LASTEXITCODE -ne 0){$Fail++}
Write-Host '[RUN] tools\contracts\check_breaking.py'
& $PythonExe -B (Join-Path $RepoRoot 'tools\contracts\check_breaking.py')
if($LASTEXITCODE -ne 0){$Fail++}

$Tests=@(
 'tests.test_benchmark_scenarios','tests.test_publication_sanitization','tests.test_s1_contracts','tests.test_s2_matter_store','tests.test_s2_public_entry',
 'tests.test_s3_host_adapter','tests.test_s4_providers','tests.test_s5_manuals_observer','tests.test_s6_qc_finalization',
 'tests.test_word_template','tests.test_s7_release','tests.test_s8_isolation',
 'tests.test_runtime_environment','tests.test_workbuddy_yaml','tests.test_u1_contracts','tests.test_u2_runtime',
 'tests.conformance.test_runtime_adapter_conformance','tests.test_u4_workbuddy_adapter','tests.test_u6_sanitization','tests.test_u7_behavior','tests.test_u8_reuse','tests.test_u9_projection','tests.test_u10_external_privacy',
 'tests.test_knowledge_packs','tests.test_jc_adapter','tests.test_experience_layer',
 'tests.test_jc_real_integration','tests.test_e2e_local_chain',
 'tests.test_business_inputs','tests.test_business_selection','tests.test_business_packs',
 'tests.test_business_projection','tests.test_business_delivery','tests.test_business_delivery_integration',
 'tests.test_lmm_contracts','tests.test_lmm_source','tests.test_lmm_e2e','tests.test_lmm_delivery','tests.test_lmm_main_chain','tests.test_lmm_concurrency',
 'tests.test_jusbench_business_contracts'
)
& $PythonExe -B -m unittest @Tests -v
if($LASTEXITCODE -ne 0){$Fail++}
& git -C $RepoRoot diff --check
if($LASTEXITCODE -ne 0){$Fail++}
& git -C $RepoRoot diff --cached --check
if($LASTEXITCODE -ne 0){$Fail++}
& git -C $RepoRoot rev-parse --verify 'HEAD^{commit}' *> $null
if($LASTEXITCODE -eq 0){
  & git -C $RepoRoot diff-tree --check --root -r -m --no-commit-id HEAD
  if($LASTEXITCODE -ne 0){$Fail++}
}
else{Write-Host '[FAIL] committed HEAD unavailable'; $Fail++}

$Resolved=[System.IO.Path]::GetFullPath($VerifyTemp)
if($Resolved.StartsWith($TempBase+'\',[System.StringComparison]::OrdinalIgnoreCase) -and (Split-Path $Resolved -Leaf).StartsWith('legal-harness-verify-')){Remove-Item -LiteralPath $Resolved -Recurse -Force}
else{Write-Host "[FAIL] unsafe cleanup target: $Resolved"; $Fail++}
Write-Host "[SUMMARY] blocking failures: $Fail"
if($Fail -eq 0){exit 0}
exit 1
