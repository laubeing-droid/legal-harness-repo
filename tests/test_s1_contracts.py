from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
from harness.contract_validation import validate_node_result, validate_target_public_request  # noqa: E402
from harness.generated_contracts import ROLE_CONTRACT_HASHES  # noqa: E402


def request(**changes: object) -> dict[str, object]:
    value: dict[str, object] = {
        "schema_version": "1.0", "task_id": "task-1", "matter_id": "matter-1",
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "test", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": "cas://materials", "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }
    value.update(changes)
    return value


class TargetRequestTests(unittest.TestCase):
    def test_generated_runtime_contracts_include_core_emitted_fields(self) -> None:
        task_plan = json.loads((ROOT / "rules/contracts/task-plan.schema.json").read_text(encoding="utf-8"))
        qc_receipt = json.loads((ROOT / "rules/contracts/qc-receipt.schema.json").read_text(encoding="utf-8"))
        document_receipt = json.loads((ROOT / "rules/contracts/document-receipt.schema.json").read_text(encoding="utf-8"))
        visual_receipt = json.loads((ROOT / "rules/contracts/visual-check-receipt.schema.json").read_text(encoding="utf-8"))
        node_ticket = json.loads((ROOT / "rules/contracts/node-ticket.schema.json").read_text(encoding="utf-8"))
        knowledge_snapshot = json.loads((ROOT / "rules/contracts/knowledge-snapshot.schema.json").read_text(encoding="utf-8"))
        deadline_receipt = json.loads((ROOT / "rules/contracts/statutory-deadline-receipt.schema.json").read_text(encoding="utf-8"))
        node_result = json.loads((ROOT / "rules/contracts/node-results/issue_frame.schema.json").read_text(encoding="utf-8"))
        self.assertIn("task_items", task_plan["required"])
        self.assertIn("graph_hash", qc_receipt["required"])
        self.assertTrue({
            "privacy_check_hash", "privacy_checked_value_count",
            "document_contract_ref", "document_contract_hash",
        }.issubset(document_receipt["required"]))
        self.assertTrue({
            "run_id", "preparation_hmac", "privacy_check_hash", "document_contract_hash",
        }.issubset(visual_receipt["required"]))
        self.assertIn("outputs", node_result["required"])
        self.assertEqual(node_result["properties"]["outputs"]["minItems"], 1)
        self.assertIn("knowledge_provider_handle", node_ticket["required"])
        self.assertIn("deadline_rules", knowledge_snapshot["required"])
        self.assertTrue({
            "rule_version", "event_time_field", "boundary_inclusive",
            "holiday_calendar_version", "calculation_steps",
        }.issubset(deadline_receipt["required"]))

    def test_external_cannot_submit_authority_fields(self) -> None:
        for field in ("PASS", "HostEvidence", "FIXED", "active"):
            value = request()
            value[field] = True
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_target_public_request(value)

    def test_agent_claim_status_is_open_only(self) -> None:
        claim = {
            "schema_version": "1.0", "claim_id": "claim-fake", "claim_type": "legal",
            "proposition": "未核实规则", "source_refs": ["cas://source"],
            "confidence": 1.0, "status": "VERIFIED",
        }
        result = {
            "schema_version": "1.0", "node_id": "unresolved_law",
            "role_id": "legal-research-agent",
            "role_contract_hash": ROLE_CONTRACT_HASHES["legal-research-agent"],
            "artifacts": [],
            "outputs": [{"output_kind": "legal_research", "artifact_sha256": "0" * 64}],
            "claims": [claim],
            "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
            "open_gaps": [],
        }
        with self.assertRaisesRegex(ValueError, "node_result_contract_invalid"):
            validate_node_result("unresolved_law", result)

    def test_tool_artifact_is_outside_legal_dag(self) -> None:
        with self.assertRaisesRegex(ValueError, "legal_output_type_invalid"):
            validate_target_public_request(request(output_type="tool_artifact"))
        validate_target_public_request(request(
            task_type="tool", work_mode="FAST_DELIVERY", output_type="tool_artifact",
            matter_profile_ref=None, materials_manifest_ref=None,
            tool_operation="CALCULATE_AMOUNT", tool_input_ref="cas://input",
        ))

    def test_targeted_formal_requires_closed_target_and_base(self) -> None:
        with self.assertRaisesRegex(ValueError, "targeted_base_artifact_required"):
            validate_target_public_request(request(
                work_mode="TARGETED_ISSUE", output_type="formal_document",
                target_scope={"kind": "paragraph", "id": "p1", "description": None},
                document_contract_ref="cas://document",
            ))
        validate_target_public_request(request(
            work_mode="TARGETED_ISSUE", output_type="formal_document",
            target_scope={"kind": "paragraph", "id": "p1", "description": None},
            base_artifact_ref="cas://base", document_contract_ref="cas://document",
        ))

    def test_recover_inherits_parent_contract(self) -> None:
        with self.assertRaisesRegex(ValueError, "recover_parent_contract_required"):
            validate_target_public_request(request(work_mode="RECOVER_RUN"))
        validate_target_public_request(request(
            work_mode="RECOVER_RUN", resume_run_id="run-1",
            parent_output_contract_ref="cas://parent-output",
        ))

    def test_matrix_is_complete(self) -> None:
        matrix = json.loads((ROOT / "rules/generated/mode-output-target-interaction-matrix.json").read_text(encoding="utf-8"))
        self.assertEqual(matrix["case_count"], 4 * 5 * 6 * 3)
        self.assertEqual(len(matrix["case_ids"]), 4 * 5 * 6 * 3)
        self.assertEqual(len(set(matrix["case_ids"])), 4 * 5 * 6 * 3)
        policy = json.loads((ROOT / "rules/contracts/contract-catalog.json").read_text(encoding="utf-8"))["matrix_policy"]
        expected_negatives = (len(policy["targets"]) - len(policy["targeted_formal_targets"])) * len(policy["interactions"])
        self.assertEqual(len(matrix["negative_cases"]), expected_negatives)


if __name__ == "__main__":
    unittest.main()
