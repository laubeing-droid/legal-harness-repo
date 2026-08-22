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
    if SCHEMA_VERSION != 6:
        errors.append(f"matter_store_schema_not_v6:{SCHEMA_VERSION}")
    policy = load_qc_policy()
    if policy["formal_required_planes"] != ["runtime_integrity", "substance_qc", "document_check"]:
        errors.append("formal_three_qc_planes_not_exact")
    defect = json.loads((ROOT / "rules/contracts/defect.schema.json").read_text(encoding="utf-8"))
    statuses = defect["properties"]["status"]["enum"]
    if statuses != ["OPEN", "IN_REPAIR", "FIXED", "ACCEPTED_GAP"]:
        errors.append(f"defect_statuses_invalid:{statuses}")
    document_types = json.loads((ROOT / "rules/document-types.json").read_text(encoding="utf-8"))
    if set(document_types) != {
        "schema_version", "document_types", "expression_groups", "required_external_evidence",
    } or len(document_types.get("document_types", {})) != 10:
        errors.append("ten_document_types_static_taxonomy_invalid")
    if "production_ready" in document_types or "reason" in document_types or "CLOSED_BLOCK" in json.dumps(document_types):
        errors.append("document_type_taxonomy_dynamic_readiness_forbidden")
    if set(document_types.get("expression_groups", {})) != {"litigation_document", "legal_analysis", "evidence_trial", "lawyer_letter"}:
        errors.append("four_expression_groups_invalid")
    if set(document_types.get("required_external_evidence", [])) != {
        "template_map_hash", "expression_corpora", "manual_index_receipt", "user_authorization",
    }:
        errors.append("finalization_external_evidence_set_invalid")
    legacy = [
        "templates", "profile/expression", "profile/library/known-issues",
        "tools/workflow-tools/expression",
    ]
    for relative in legacy:
        if (ROOT / relative).exists():
            errors.append(f"legacy_surface_present:{relative}")
    word = (ROOT / "tools/workflow-tools/harness/word_template.py").read_text(encoding="utf-8")
    for marker in (
        "CONTENT_KINDS", "protected_fingerprint", "template_hash_drift", "privacy_violation",
        "output_exists_refused", "ElementTree.fromstring", "unicodedata.normalize", "root.itertext",
        "external_relationship_forbidden", "template_ooxml_invalid",
    ):
        if marker not in word:
            errors.append(f"word_contract_marker_missing:{marker}")
    if "unique_text_placeholder" in word or "_fill_bookmark" in word:
        errors.append("legacy_text_or_bookmark_slot_still_reachable")
    finalization = (ROOT / "tools/workflow-tools/harness/finalization.py").read_text(encoding="utf-8")
    for marker in (
        "visual_receipt_hmac_invalid", "finalize_run_atomic", "word_wps_visual_inspector_missing",
        "document_contract_hash", "preparation_hmac", "authoritative_run_open_gaps",
        "artifact_refs_for_node_output", "formal_template_contract_mismatch",
        "finalization_assets_receipt_hmac_invalid", "template_map_hash_drift",
        "expression_corpus_hash_drift", "manual_index_receipt_not_ready",
        "readiness_evidence_hash", "formal_readiness_evidence_changed",
        "formal_output_name_case_collision",
        "promotion-intent.json", "formal_promotion_intent_hmac_invalid",
        "formal_promotion_recovery_hash_changed", "os.link(temporary, intent_path)",
        "os.rename(staging, target)",
    ):
        if marker not in finalization:
            errors.append(f"finalization_marker_missing:{marker}")
    qc_source = (ROOT / "tools/workflow-tools/harness/qc.py").read_text(encoding="utf-8")
    for marker in ("qc_basis_hash", "receipt_hmac", "qc-receipt-verification.key"):
        if marker not in qc_source:
            errors.append(f"qc_authority_marker_missing:{marker}")
    store_source = (ROOT / "tools/workflow-tools/harness/matter_store.py").read_text(encoding="utf-8")
    for marker in (
        "human_decision_receipts", "human_decision_signature_invalid",
        "human_decision_already_consumed", "defect_fix_proof_required",
        "fix_artifact_ref not in evidence_refs", "self.cas.verify(reference[6:])",
        "defect_run_lineage_invalid", "defect_resolution_lineage_invalid",
        "defect_fix_evidence_not_causal_run_output",
        "qc_receipt_hmac_invalid", "qc_receipt_authoritative_state_mismatch",
        "authoritative_artifact_set_mismatch", "terminal_document_receipt_hmac_invalid",
        "terminal_formal_output_not_exact", "terminal_cancelled_node_not_authorized",
        "accepted_gap_defect:",
    ):
        if marker not in store_source:
            errors.append(f"defect_governance_marker_missing:{marker}")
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
    if not {"qc_basis_hash", "receipt_hmac"}.issubset(qc_receipt.get("required", [])):
        errors.append("qc_receipt_state_seal_fields_missing")
    receipt = json.loads((ROOT / "docs/upgrades/20260822-s6-legacy-content-receipt.json").read_text(encoding="utf-8"))
    if receipt.get("source_count") != 281 or receipt.get("snapshot_verified_count") != 281:
        errors.append("legacy_snapshot_not_byte_verified_281")
    configured_template_root = os.environ.pop("LH_WORD_TEMPLATE_ROOT", None)
    try:
        with tempfile.TemporaryDirectory() as temporary:
            service = FinalizationService(MatterStore(Path(temporary) / "state"))
            readiness = service.readiness()
            if readiness.get("status") != "CLOSED_BLOCK" or "ten_user_word_templates" not in readiness.get("reason", ""):
                errors.append(f"formal_readiness_default_not_closed:{readiness}")
    finally:
        if configured_template_root is not None:
            os.environ["LH_WORD_TEMPLATE_ROOT"] = configured_template_root
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[OK] S6: one DefectRegistry, three QC planes, hash-bound external finalization assets; absent assets remain CLOSED_BLOCK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
