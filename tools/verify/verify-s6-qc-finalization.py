#!/usr/bin/env python3
"""S6 live verifier: three QC planes, Defect history, Word boundary and honest BLOCK."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.finalization import FinalizationService  # noqa: E402
from harness.matter_store import MatterStore, SCHEMA_VERSION  # noqa: E402
from harness.qc import load_qc_policy  # noqa: E402


def main() -> int:
    errors: list[str] = []
    if SCHEMA_VERSION != 11:
        errors.append(f"matter_store_schema_outdated:{SCHEMA_VERSION}")
    policy = load_qc_policy()
    if policy["formal_required_planes"] != ["runtime_integrity", "substance_qc", "document_check"]:
        errors.append("formal_three_qc_planes_not_exact")
    defect = json.loads((ROOT / "rules/contracts/defect.schema.json").read_text(encoding="utf-8"))
    statuses = defect["properties"]["status"]["enum"]
    if statuses != ["OPEN", "IN_REPAIR", "FIXED", "ACCEPTED_GAP"]:
        errors.append(f"defect_statuses_invalid:{statuses}")
    document_types = json.loads((ROOT / "rules/document-types.json").read_text(encoding="utf-8"))
    if set(document_types) != {
        "schema_version", "document_types", "expression_groups",
    } or len(document_types.get("document_types", {})) != 10:
        errors.append("ten_document_types_static_taxonomy_invalid")
    if "production_ready" in document_types or "reason" in document_types or "CLOSED_BLOCK" in json.dumps(document_types):
        errors.append("document_type_taxonomy_dynamic_readiness_forbidden")
    if set(document_types.get("expression_groups", {})) != {"litigation_document", "legal_analysis", "evidence_trial", "lawyer_letter"}:
        errors.append("four_expression_groups_invalid")
    if "required_external_evidence" in document_types:
        errors.append("finalization_external_evidence_gate_still_present")
    legacy = [
        "templates", "profile/expression", "profile/library/known-issues",
        "tools/workflow-tools/expression",
    ]
    for relative in legacy:
        if (ROOT / relative).exists():
            errors.append(f"legacy_surface_present:{relative}")
    word = (ROOT / "src/legal_harness/word_template.py").read_text(encoding="utf-8")
    for marker in (
        "CONTENT_KINDS", "protected_fingerprint", "template_hash_drift", "privacy_violation",
        "output_exists_refused", "ElementTree.fromstring", "unicodedata.normalize", "root.itertext",
        "external_relationship_forbidden", "template_ooxml_invalid",
        "def apply_default_style", "def final_document_check",
    ):
        if marker not in word:
            errors.append(f"word_contract_marker_missing:{marker}")
    if "unique_text_placeholder" in word or "_fill_bookmark" in word:
        errors.append("legacy_text_or_bookmark_slot_still_reachable")
    finalization = (ROOT / "src/legal_harness/finalization.py").read_text(encoding="utf-8")
    for marker in (
        # SPLIT-LOCAL-3: content-hash receipts, default-style fallback, and a real
        # final-file check replace the HMAC/visual-receipt/asset machinery.
        "finalize_run_atomic", "document_contract_hash",
        "authoritative_run_open_gaps", "artifact_refs_for_node_output",
        "formal_document_type_contract_mismatch", "formal_output_name_case_collision",
        "formal_promotion_recovery_hash_changed", "os.rename(staging, target)",
        "formal_fills_not_document_check_passed", '"NEEDS_FINAL_CHECK"',
        "self._final_check_typed(check_target, values)", "self._final_check_typed(target, values)",
        "return final_document_check(path, values)",
        '"style_source"', '"default_style"', '"user_template"', "apply_default_style",
    ):
        if marker not in finalization:
            errors.append(f"finalization_marker_missing:{marker}")
    for retired in (
        "visual_receipt", "preparation_hmac", "finalization_assets_receipt",
        "readiness_evidence", "promotion-intent.json", "_receipt_key",
    ):
        if retired in finalization:
            errors.append(f"retired_finalization_machinery_present:{retired}")
    qc_source = (ROOT / "src/legal_harness/qc.py").read_text(encoding="utf-8")
    for marker in ("qc_basis_hash", 'payload["receipt_sha256"]'):
        if marker not in qc_source:
            errors.append(f"qc_authority_marker_missing:{marker}")
    for retired in ("receipt_hmac", "qc-receipt-verification.key", "_receipt_key"):
        if retired in qc_source:
            errors.append(f"retired_qc_key_machinery_present:{retired}")
    store_source = (ROOT / "src/legal_harness/state/matter_store.py").read_text(encoding="utf-8")
    for marker in (
        "human_decision_receipts", "human_decision_fields_not_closed",
        "human_decision_already_consumed", "defect_fix_proof_required",
        "fix_artifact_ref not in evidence_refs", "self.cas.verify(reference[6:])",
        "defect_run_lineage_invalid", "defect_resolution_lineage_invalid",
        "defect_fix_evidence_not_causal_run_output",
        "qc_receipt_digest_invalid", "qc_receipt_authoritative_state_mismatch",
        "authoritative_artifact_set_mismatch", "terminal_document_receipt_digest_invalid",
        "terminal_formal_output_not_exact", "terminal_cancelled_node_not_authorized",
        "accepted_gap_defect:",
    ):
        if marker not in store_source:
            errors.append(f"defect_governance_marker_missing:{marker}")
    for retired in ("qc_receipt_hmac_invalid", "terminal_document_receipt_hmac_invalid", "human_decision_signature_invalid"):
        if retired in store_source:
            errors.append(f"retired_receipt_hmac_marker_present:{retired}")
    public_source = (ROOT / "tools/workflow-tools/harness/public_entry.py").read_text(encoding="utf-8")
    for marker in ("--human-decision-receipt-json", "--accept-defect-gap-json"):
        if marker not in public_source:
            errors.append(f"human_decision_intake_missing:{marker}")
    document_contract = json.loads((ROOT / "rules/contracts/document-contract.schema.json").read_text(encoding="utf-8"))
    if "production_ready" in document_contract.get("properties", {}) or "production_ready" in document_contract.get("required", []):
        errors.append("document_contract_derived_readiness_forbidden")
    human_decision = json.loads((ROOT / "rules/contracts/human-decision-receipt.schema.json").read_text(encoding="utf-8"))
    if human_decision.get("properties", {}).get("single_use") != {"const": True}:
        errors.append("human_decision_single_use_contract_missing")
    document_receipt = json.loads((ROOT / "rules/contracts/document-receipt.schema.json").read_text(encoding="utf-8"))
    required_receipt_fields = {
        "privacy_check_hash", "privacy_checked_value_count",
        "document_contract_ref", "document_contract_hash",
    }
    if not required_receipt_fields.issubset(document_receipt.get("required", [])):
        errors.append("document_receipt_runtime_fields_missing")
    qc_receipt = json.loads((ROOT / "rules/contracts/qc-receipt.schema.json").read_text(encoding="utf-8"))
    if not {"qc_basis_hash", "receipt_sha256"}.issubset(qc_receipt.get("required", [])):
        errors.append("qc_receipt_state_seal_fields_missing")
    receipt = json.loads((ROOT / "docs/upgrades/20260822-s6-legacy-content-receipt.json").read_text(encoding="utf-8"))
    if receipt.get("source_count") != 281 or receipt.get("snapshot_verified_count") != 281:
        errors.append("legacy_snapshot_not_byte_verified_281")
    configured_template_root = os.environ.pop("LH_WORD_TEMPLATE_ROOT", None)
    try:
        with tempfile.TemporaryDirectory() as temporary:
            service = FinalizationService(MatterStore(Path(temporary) / "state"))
            readiness = service.readiness()
            if readiness.get("status") != "PASS" or readiness.get("default_style_fallback") is not True:
                errors.append(f"formal_readiness_not_informational_pass:{readiness}")
            if not isinstance(readiness.get("template_available"), dict) or set(readiness["template_available"]) != set(readiness.get("document_types", [])):
                errors.append(f"formal_readiness_template_availability_not_informational:{readiness}")
    finally:
        if configured_template_root is not None:
            os.environ["LH_WORD_TEMPLATE_ROOT"] = configured_template_root
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[OK] S6: one DefectRegistry, three QC planes, sha256 content-hash receipts; readiness informational with default-style fallback and a real final-file check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
