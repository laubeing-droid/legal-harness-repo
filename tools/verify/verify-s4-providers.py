#!/usr/bin/env python3
"""Verify S4 provider contracts, public tool routing, and honest external blocks."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402


REQUIRED_SCHEMA_FIELDS = {
    "materials-manifest.schema.json": {"source_hashes", "expected_count", "accounted_count", "usable_count", "unusable_count", "coverage_complete", "open_gaps", "manifest_hash"},
    "material-segment.schema.json": {"source_hash", "page_number", "extraction_method", "provider_id", "ocr_confidence", "usable", "open_gaps"},
    "knowledge-snapshot.schema.json": {"provider_version", "holiday_calendar_version", "query_hash", "provider_receipt_hash", "current_claim_refs", "historical_claim_refs", "source_hashes", "deadline_rules", "snapshot_hash"},
    "calculation-receipt.schema.json": {"formula", "inputs", "rounding", "amount_minor_units", "source_refs", "result_hash"},
    "statutory-deadline-receipt.schema.json": {"rule_claim_ref", "rule_version", "knowledge_snapshot_ref", "trigger_event_ref", "trigger_at", "event_time_field", "counting_mode", "duration_days", "start_offset_days", "boundary_inclusive", "holiday_calendar_version", "calculation_steps", "calculation_hash"},
    "provider-block-receipt.schema.json": {"operation", "reason", "input_hash", "open_gaps"},
}


def tool_request(input_ref: str) -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": "s4-knowledge", "matter_id": "s4-matter", "task_type": "tool",
        "work_mode": "FAST_DELIVERY", "output_type": "tool_artifact", "interaction_mode": "GUIDED",
        "objective": "verify external knowledge block", "matter_profile_ref": None, "materials_manifest_ref": None,
        "target_scope": None, "base_artifact_ref": None, "resume_run_id": None,
        "parent_output_contract_ref": None, "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None, "tool_operation": "KNOWLEDGE_QUERY",
        "tool_input_ref": input_ref,
    }


def main() -> int:
    errors: list[str] = []
    provider_path = ROOT / "tools/workflow-tools/harness/providers.py"
    provider_text = provider_path.read_text(encoding="utf-8") if provider_path.is_file() else ""
    for identity in (
        "MaterialManifestBuilder", "KnowledgeProviderPort", "KnowledgeSnapshotService",
        "CalculationProvider", "StatutoryDeadlineService", "ProviderHub",
    ):
        if f"class {identity}" not in provider_text:
            errors.append(f"provider_identity_missing:{identity}")
    for forbidden in ("research-connectors.legal-knowledge", "float(amount", "datetime.now("):
        if forbidden in provider_text:
            errors.append(f"provider_forbidden_backing:{forbidden}")
    for filename, required in REQUIRED_SCHEMA_FIELDS.items():
        path = ROOT / "rules/contracts" / filename
        if not path.is_file():
            errors.append(f"provider_schema_missing:{filename}")
            continue
        schema = json.loads(path.read_text(encoding="utf-8"))
        properties = set(schema.get("properties", {}))
        if not required <= properties or not required <= set(schema.get("required", [])):
            errors.append(f"provider_schema_fields_missing:{filename}:{sorted(required - properties)}")
    public_schema = json.loads((ROOT / "rules/contracts/public-request.schema.json").read_text(encoding="utf-8"))
    if not {"tool_operation", "tool_input_ref"} <= set(public_schema.get("required", [])):
        errors.append("public_tool_provider_contract_missing")
    with tempfile.TemporaryDirectory(prefix="lh-s4-verify-") as temporary:
        service = ApplicationService(Path(temporary))
        knowledge_input = {
            "schema_version": "1.0", "query": "current law", "as_of": "2026-08-22T00:00:00+08:00",
            "jurisdiction": "fujian", "include_historical": False,
        }
        sha256 = service.store.cas.put_bytes(json.dumps(knowledge_input).encode("utf-8"))["sha256"]
        result = service.start(tool_request(f"cas://{sha256}"))
        if result.get("status") != "CLOSED_BLOCK" or result.get("receipt", {}).get("reason") != "external_knowledge_provider_unavailable":
            errors.append("external_knowledge_provider_not_honestly_blocked")
        artifact_ref = result.get("artifact_ref", "")
        if not isinstance(artifact_ref, str) or not artifact_ref.startswith("cas://"):
            errors.append("provider_block_receipt_not_in_cas")
        connection = sqlite3.connect(service.store.database_path)
        try:
            version = connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            table = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='provider_receipts'").fetchone()
            count = connection.execute("SELECT COUNT(*) FROM provider_receipts").fetchone()[0] if table else 0
        finally:
            connection.close()
        if version is None or int(version[0]) < 2 or table is None or count != 1:
            errors.append(f"provider_receipt_not_in_single_core:{version}:{table}:{count}")
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[PASS] S4 material/knowledge/calculation/deadline providers; unconfigured external knowledge remains CLOSED_BLOCK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
