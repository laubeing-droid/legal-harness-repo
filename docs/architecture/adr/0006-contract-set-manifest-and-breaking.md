# ADR-0006: Contract Set Manifest, deterministic generation and breaking checker

Status: Accepted (unified v3 U1) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §6.1, §11.1

## Decision

- The Contract Set comprises `rules/contracts/**` (catalog schemas, runtime/, adapters/,
  behavior/, external/, sanitization), `rules/role-contracts/*.json` and `rules/generated/*`.
- `tools/contracts/generate_contract_set_manifest.py` emits
  `rules/contracts/contract-set-manifest.json` (exact sha256/bytes per file, UTF-8,
  byte-ordered, no timestamps, no absolute paths). Two consecutive runs are byte-identical,
  enforced by `tools/contracts/check_generated_clean.py`.
- External anonymizer schemas are exact byte copies locked by
  `rules/contracts/external-contract-lock.json`; `tools/verify/verify-external-contracts.py`
  fails on any drift, unregistered schema or non-example trust key.
- `tools/contracts/check_breaking.py --against-git-ref` compares against the verified
  baseline ref in `rules/contracts/breaking-baseline-ref.txt` (initially the U0 freeze
  commit). Removed files/required fields, narrowed enums, role/generated surface changes and
  external lock edits fail; additive changes pass.
- Generator outputs (schemas, agent surfaces, node-result schemas, matrix, role policies,
  generated Python/TS) remain generated artifacts; hand edits are overwritten and detected.
