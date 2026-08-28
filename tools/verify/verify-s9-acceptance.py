#!/usr/bin/env python3
"""Verify S9 can advance only on independent, release-bound external evidence."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
errors: list[str] = []

inputs = json.loads((ROOT / "rules/acceptance-inputs.json").read_bytes())
expected = {
    "qualified_workbuddy": "host_owner",
    "external_knowledge_provider": "knowledge_owner",
    "ten_real_docx_templates": "template_owner",
    "user_authored_manuals": "user",
    "real_business_materials": "data_owner",
    "evaluator_gold_and_rubric": "independent_evaluator",
    "independent_lawyer_blind_review": "independent_lawyer",
    "signed_PRE_LIVE_reports": "independent_acceptance",
    "final_activation_authorization": "user",
}
if set(inputs) != {"schema_version", "inputs"} or inputs.get("schema_version") != "1.0":
    errors.append("acceptance_input_registry_not_static_closed")
rows = inputs.get("inputs", [])
if (
    not isinstance(rows, list)
    or any(not isinstance(row, dict) or set(row) != {"id", "owner"} for row in rows)
    or {row["id"]: row["owner"] for row in rows} != expected
):
    errors.append("acceptance_input_owner_registry_drift")

readiness = json.loads((ROOT / "rules/current-readiness.json").read_bytes())
if set(readiness.get("blockers", [])) != set(expected) or len(readiness.get("blockers", [])) != len(expected):
    errors.append("current_readiness_blocker_denominator_drift")
if (
    readiness.get("releaseable") is not False
    or readiness.get("status") != "BLOCKED"
    or readiness.get("activation_performed") is not False
):
    errors.append("current_readiness_snapshot_not_blocked")
expectation = readiness.get("gate_expectation", {})
if expectation != {
    "gate_ids": 22, "phases": ["PRE", "LIVE"],
    "signed_reports_required": 44, "skip_allowed": False,
}:
    errors.append("current_readiness_gate_expectation_drift")

schema = json.loads((ROOT / "rules/contracts/acceptance-evidence.schema.json").read_bytes())
if schema.get("additionalProperties") is not False or set(schema.get("required", [])) != set(schema.get("properties", {})):
    errors.append("acceptance_evidence_contract_not_exact")
schema_text = json.dumps(schema, ensure_ascii=False)
for marker in (
    "owner_key_id", "gate_report_hashes", "business_coverage", "target_host_performance",
    "model_cost", "independent_review", "runtime_manifest_hash", "gold_manifest_hash",
    "blind_review_hash",
):
    if marker not in schema_text:
        errors.append(f"acceptance_contract_marker_missing:{marker}")
if '"maxItems": 44' not in schema_text or '"maxItems": 5' not in schema_text:
    errors.append("acceptance_contract_denominator_missing")

runner = (ROOT / "tools/acceptance/acceptance_runner.py").read_text(encoding="utf-8")
for marker in (
    "validate_contract_payload", "assess_gate_reports", "validate_owner_verification_keys",
    "owner_key_id", "signed gate input does not bind the verified 44 reports",
    "five-business acceptance coverage incomplete", "target host performance evidence failed",
    "model cost evidence failed", "independent review evidence failed",
    "evaluator_payload_forbidden", "_validate_package_path", "duplicate_package_path",
    "case_insensitive_package_path_collision", "not_after=acceptance_started_at", 'overall == "PASS"',
    "verified_PRE_LIVE_gate_reports", "no_verified_release_bound_PRE_LIVE_gate_reports",
    "is_junction", "outside protected credentials",
):
    if marker not in runner:
        errors.append(f"acceptance_runtime_marker_missing:{marker}")
if '"security_contracts": {"status": "PASS"' in runner:
    errors.append("acceptance_security_contracts_frozen_to_static_pass")
activation = (ROOT / "src/legal_harness/governance/activation_controller.py").read_text(encoding="utf-8")
for marker in (
    "evaluator_owner", "evaluator_key_id", "verification keys must be independent across owners",
    "expires_at", "invalid_time_window", "phase_time_reversed",
):
    if marker not in activation:
        errors.append(f"gate_independence_marker_missing:{marker}")
for forbidden in ("model self", "NOT_EXERCISED"):
    if forbidden.lower() in runner.lower():
        errors.append(f"dishonest_acceptance_path:{forbidden}")

test_text = (ROOT / "tests/test_s9_acceptance.py").read_text(encoding="utf-8")
for marker in (
    "complete_external_evidence_passes", "tamper_wrong_release_missing_item",
    "cross_owner_key_reuse_and_replacement", "evaluator_payload_fail_package_scan",
    "windows_unsafe_duplicate_and_case_colliding", "future-gate-report",
    "owner_key_registry_must_resolve_inside_protected_credentials",
):
    if marker not in test_text:
        errors.append(f"acceptance_negative_test_missing:{marker}")

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] S9 current snapshot BLOCKED; signed 44-gate, five-business, performance/cost and independent-review evidence can PASS")
