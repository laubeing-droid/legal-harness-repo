#!/usr/bin/env python3
"""Verify current manual/machine asset traceability after legacy Skill retirement."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
errors = []

if (ROOT / "skills/practice").exists() or (ROOT / "experience").exists() or (ROOT / "profile/expression").exists():
    errors.append("retired_legacy_business_asset_root_present")
routing = json.loads((ROOT / "rules/manual-routing.yaml").read_bytes())
if len(routing.get("layers", {}).get("L3", [])) != 5 or "confirmation" in routing:
    errors.append("manual_routing_direct_production_drift")
if (ROOT / "manuals/confirmation-ledger.jsonl").exists():
    errors.append("manual_confirmation_ledger_present")

manifest = json.loads((ROOT / "rules/generated/role-contract-manifest.json").read_bytes())
for relative, expected in manifest.get("generated_files", {}).items():
    path = ROOT / relative
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        errors.append(f"role_contract_trace_drift:{relative}")
coverage = json.loads((ROOT / "docs/upgrades/20260823-manuals-direct-production-coverage.json").read_bytes())
if (coverage.get("source_count"), coverage.get("rewrite_count"), coverage.get("obsolete_count"), coverage.get("unaccounted_count")) != (938, 896, 42, 0):
    errors.append("direct_production_coverage_not_closed")
manuals = {path.relative_to(ROOT).as_posix() for path in (ROOT / "manuals").rglob("*.md")}
if set(coverage.get("manual_hashes", {})) != manuals:
    errors.append("direct_production_manual_set_drift")
allowlist = json.loads((ROOT / "rules/package-allowlist.json").read_bytes())
if {path for path in allowlist["exact_files"] if path.startswith("manuals/")} != manuals:
    errors.append("package_manual_allowlist_not_exact")
closure = json.loads((ROOT / "rules/requirement-closure.json").read_bytes())
assigned = [item for values in closure["stage_assignment"].values() for item in values]
if len(assigned) != 54 or len(set(assigned)) != 54:
    errors.append("P0_P1_P2_traceability_not_closed")

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] asset traceability: direct-production manuals, five roles and 54 remediation items closed locally or externally")
