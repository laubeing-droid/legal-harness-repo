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
if len(routing.get("layers", {}).get("L3", [])) != 5 or routing.get("confirmation", {}).get("required_decision") != "USER_CONFIRMED_AUTHORSHIP":
    errors.append("manual_routing_or_confirmation_drift")
ledger = ROOT / routing["confirmation"]["ledger"]
if ledger.exists():
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    if any(row.get("status") != "pending_user_authorship" or row.get("production_active") is not False for row in rows):
        errors.append("machine_manual_claimed_user_confirmation")

manifest = json.loads((ROOT / "rules/generated/role-contract-manifest.json").read_bytes())
for relative, expected in manifest.get("generated_files", {}).items():
    path = ROOT / relative
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        errors.append(f"role_contract_trace_drift:{relative}")
receipt = json.loads((ROOT / "docs/upgrades/20260822-s5-manual-remediation-receipt.json").read_bytes())
if receipt.get("snapshot_verified_count") != receipt.get("source_count") or receipt.get("snapshot_verified_count") != 938:
    errors.append("legacy_retirement_receipt_not_closed")
closure = json.loads((ROOT / "rules/requirement-closure.json").read_bytes())
assigned = [item for values in closure["stage_assignment"].values() for item in values]
if len(assigned) != 54 or len(set(assigned)) != 54:
    errors.append("P0_P1_P2_traceability_not_closed")

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] asset traceability: 938 legacy files retired, manuals pending user authorship, five roles and 54 remediation items closed locally or externally")
