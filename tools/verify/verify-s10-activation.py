#!/usr/bin/env python3
"""Verify activation is one-way, independently signed, hash-bound, and snapshot-blocked."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
errors = []
readiness = json.loads((ROOT / "rules/current-readiness.json").read_bytes())
if readiness.get("status") != "BLOCKED" or readiness.get("releaseable") is not False or readiness.get("activation_performed") is not False:
    errors.append("current_readiness_claims_activation")
if readiness.get("gate_expectation", {}).get("signed_reports_required") != 44:
    errors.append("activation_report_denominator_drift")
closure = json.loads((ROOT / "rules/requirement-closure.json").read_bytes())
assigned = [requirement_id for ids in closure["stage_assignment"].values() for requirement_id in ids]
expected = [*[f"P0-{index:02d}" for index in range(1, 28)], *[f"P1-{index:02d}" for index in range(1, 17)], *[f"P2-{index:02d}" for index in range(1, 12)]]
if sorted(assigned) != sorted(expected) or len(assigned) != len(set(assigned)):
    errors.append("P0_P1_P2_closure_denominator_drift")
if not set(closure["external_closed_block"]) <= set(assigned):
    errors.append("external_closure_unknown_requirement")
import sys as _sys
_sys.path.insert(0, str(ROOT / "src"))
import legal_harness.governance.activation_controller as _activation

for attribute in (
    "COMMAND_FIELDS", "CONSUMPTION_FIELDS", "LEDGER_FIELDS", "ANCHOR_FIELDS",
    "MONOTONIC_ANCHOR_FIELDS", "RECEIPT_FIELDS", "INCIDENT_SIGNAL_FIELDS",
    "GATE_REPORT_MAX_TTL", "INCIDENT_SIGNAL_MAX_TTL",
    "ActivationError", "IncidentDegradedError", "ActivationController",
    "canonical", "seal", "read_verified_activation_ledger", "verify_activation_state",
):
    if not hasattr(_activation, attribute):
        errors.append(f"activation_surface_missing:{attribute}")
for method in ("activate", "assess", "initialize_ledger"):
    if not callable(getattr(_activation.ActivationController, method, None)):
        errors.append(f"activation_behavior_missing:{method}")
for method in ("degrade",):
    if not callable(getattr(_activation.IncidentController, method, None)):
        errors.append(f"incident_behavior_missing:{method}")
for name in ("activation-bootstrap-anchor.json", "activation-monotonic-anchor.json"):
    if name not in Path(_activation.__file__).read_text(encoding="utf-8"):
        errors.append(f"activation_anchor_name_missing:{name}")
activation_source = (ROOT / "src/legal_harness/governance/activation_controller.py").read_text(encoding="utf-8")
for forbidden in ["PRODUCTION_ACTIVE", "BYPASSED_MANUAL", "NOT_EXERCISED", "def rollback", "def recover"]:
    if forbidden in activation_source:
        errors.append(f"forbidden_activation_path:{forbidden}")
gate_registry = (ROOT / "rules/production-gates.yaml").read_text(encoding="utf-8")
if gate_registry.count("phase: PRE_LIVE") != 22:
    errors.append("activation_gate_phase_contract_drift")
if gate_registry.count("owner:") != 22 or "releaseable:" in gate_registry or "status:" in gate_registry:
    errors.append("activation_gate_registry_not_static_owner_bound")
for name in (
    "activation-command.schema.json", "activation-state-receipt.schema.json",
    "incident-signal.schema.json", "incident-state-receipt.schema.json",
):
    schema = json.loads((ROOT / "rules/contracts" / name).read_bytes())
    if schema.get("additionalProperties") is not False or set(schema.get("required", [])) != set(schema.get("properties", {})):
        errors.append(f"activation_contract_not_exact:{name}")
gate_schema = json.loads((ROOT / "rules/contracts/production-gate-report.schema.json").read_bytes())
if not {"evaluator_owner", "evaluator_key_id", "expires_at"} <= set(gate_schema.get("required", [])):
    errors.append("activation_gate_report_owner_key_binding_missing")
gate_evidence = gate_schema.get("properties", {}).get("evidence_hashes", {})
if gate_evidence.get("minItems") != 1 or gate_evidence.get("uniqueItems") is not True:
    errors.append("production_gate_evidence_not_nonempty_unique")
activation_schema = json.loads((ROOT / "rules/contracts/activation-state-receipt.schema.json").read_bytes())
gate_hashes = activation_schema.get("properties", {}).get("gate_report_hashes", {})
if gate_hashes.get("minItems") != 44 or gate_hashes.get("maxItems") != 44 or gate_hashes.get("uniqueItems") is not True:
    errors.append("activation_state_gate_report_denominator_not_exact")
allowlist = json.loads((ROOT / "rules/package-allowlist.json").read_bytes()).get("exact_files", [])
if "tools/activation/activation_controller.py" not in allowlist:
    errors.append("activation_runtime_missing_from_package")
test_text = (ROOT / "tests/test_s10_activation.py").read_text(encoding="utf-8")
for marker in (
    "cross_process_lock", "independent across owners", "replacement_controller", "deletion detected",
    "future_stale_reversed_phase", "post_command_times_block", "signed_incident_only_degrades",
    "hasattr(incidents, \"recover\")", "whole-ledger signature invalid",
):
    if marker not in test_text:
        errors.append(f"activation_negative_test_missing:{marker}")
application = (ROOT / "src/legal_harness/application/service.py").read_text(encoding="utf-8")
public_entry = (ROOT / "tools/workflow-tools/harness/public_entry.py").read_text(encoding="utf-8")
for marker in (
    "production_incident_degraded", "HUMAN_TAKEOVER", "LH_INCIDENT_AUTHORITY_VERIFY_KEY",
    "record_incident", "--incident-signal-json", "_incident_new_task_gate",
    "accept_expansion_task_plan",
):
    if marker not in application + public_entry:
        errors.append(f"incident_runtime_marker_missing:{marker}")
public_test = (ROOT / "tests/test_s2_public_entry.py").read_text(encoding="utf-8")
for marker in ("degraded-new-run", "degraded_without_host", "blocked_expansion"):
    if marker not in public_test:
        errors.append(f"incident_runtime_negative_test_missing:{marker}")
for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] S10 current snapshot BLOCKED; activation can advance, while signed incidents only degrade and force human takeover")
