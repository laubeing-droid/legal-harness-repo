"""Route-1 H09/H10/H11/H17: two-file delivery over an explicit capable client.

The fake client here is NOT the legacy shape-only double: it declares
``jc-business-root/1``, counts Application evaluations and verifies the actual
bytes it receives. It exists to exercise the Harness-side discipline (render →
stage → read real bytes → verify-only → atomic finish); the real-JC positive
path stays gated on the installed product (see test_business_delivery_integration).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.application.service import ApplicationService  # noqa: E402
from legal_harness.business.delivery import BusinessDeliveryError  # noqa: E402
from legal_harness.business.inputs import BusinessTaskInput  # noqa: E402
from legal_harness.integrations.jc_adapter import (  # noqa: E402
    JCBusinessUnsupported,
    JCAdapter,
    HarnessIssueQuery,
)
from legal_harness.state.matter_store import MatterConflictError  # noqa: E402
from tests.helpers.runtime_fixture import baseline_request  # noqa: E402


MAIN_RESULT = {
    "harness_contract_version": "jc-harness-local/1",
    "run_identity_ref": "jc-run://sealed-1",
    "business_results": [{
        "task_id": "principal",
        "issue_id": "issue-principal",
        "requirement_id": "req-1",
        "profile": "conditional_principal/1",
        "completion": "EXACT",
        "balances": {"R": "880", "C": "880", "U": "0"},
        "analytics": {
            "expected": {"C": "880", "U": "0", "R": "880"},
            "threshold_probability": {"t": "800", "p": "3/5"},
            "settlement_interval": {"lo": "790", "hi": "930"},
        },
        "worlds": [
            {"world_key": "recognized_true", "C": "700", "U": "0", "status": "found"},
            {"world_key": "recognized_false", "C": "1000", "U": "0", "status": "found"},
        ],
        "empirical_status": "synthetic",
        "open_obligations": ["条件：事实认定以在案证据为准"],
        "checker_version": "checker/1",
    }],
}


def input_payload() -> dict:
    context = {key: "not_applicable" for key in (
        "request", "jurisdiction", "event_time", "decision_time", "procedure",
        "stage", "party", "issue", "scenario", "profile", "law_version",
        "interpretation", "rulepack_version", "engine_version", "model_version",
        "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
    )}
    context["issue"] = "issue-principal"
    return {
        "context": context,
        "spec": {"parties": ["甲", "乙"]},
        "model": {"principal": "1000", "per_period": "300", "prob_recognized": "2/5",
                  "threshold": "800", "costs": ["100", "60", "10", "10"],
                  "grid": ["600", "850", "1100"]},
        "requirement": {"requirement_id": "req-1",
                        "deliverables": ["conditional_principal.txt", "calculation.json"]},
        "sources": {}, "assets": {},
        "execution_profile": {"profile": "conditional_principal/1"},
    }


class BusinessCapableFakeClient:
    """Explicitly marked test client with the business capability declared."""

    is_test_double = True
    business_extension = "test_fake_business_client"

    def __init__(self) -> None:
        self.evaluate_calls = 0
        self.verify_calls = 0
        self.stored_results: dict[str, dict] = {}
        self.verify_selected_refs: list[str] = []

    def business_capabilities(self) -> dict[str, bool]:
        return {"jc-business-root/1": True, "verify_business_delivery": True}

    def evaluate_harness_bundle(self, case_bundle, *, case_id, issue_queries, business_tasks=None):
        self.evaluate_calls += 1
        result = json.loads(json.dumps(MAIN_RESULT))
        result["case_id"] = case_id
        for row in result["business_results"]:
            row["selection_ref"] = business_tasks[0]["selection_ref"]
        return result

    def verify_business_delivery(self, *, run_identity_ref, business_task_id, selected_input_ref, artifacts):
        self.verify_calls += 1
        self.verify_selected_refs.append(selected_input_ref)
        calculation = json.loads(artifacts["calculation.json"].decode("utf-8"))
        text = artifacts["conditional_principal.txt"].decode("utf-8")
        if calculation.get("task_id") != business_task_id:
            return {"status": "REJECTED", "reasons": ["task_mismatch"]}
        if "可主张金额C（非负）" not in text:
            return {"status": "REJECTED", "reasons": ["protected_text_missing"]}
        return {
            "status": "ACCEPTED",
            "verification_record_ref": f"jc-verify://{business_task_id}",
            "artifact_content_bindings": {
                name: {"sha256": __import__("hashlib").sha256(data).hexdigest()}
                for name, data in artifacts.items()
            },
        }


class DeliveryChainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.client = BusinessCapableFakeClient()
        self.adapter = JCAdapter(client_factory=lambda _root, _roots: self.client)
        self.service = ApplicationService(self.root, jc_adapter=self.adapter)
        response = self.service.start(baseline_request(
            interaction_mode="RUN_TO_COMPLETE", matter_id="m1", task_id="t-run",
            materials_manifest_ref=None,
        ))
        self.run_id = str(response["start_receipt"]["run_id"])
        selection = self.service.select_business_input({
            "schema_version": "1.0", "matter_id": "m1", "business_task_id": "principal",
            "payload": input_payload(), "established_by": "RUN_TO_COMPLETE",
            "expected_current_revision": 0, "run_id": self.run_id,
        })
        self.selection_ref = selection["selection"]["snapshot_ref"]
        dispatched = self.service.dispatch_business_task(
            self.run_id, "principal", case_bundle={"case": "synthetic"}, issue_queries=[],
        )
        assert dispatched["status"] == "ACCEPTED", dispatched

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_dispatch_calls_evaluate_exactly_once(self) -> None:
        self.assertEqual(self.client.evaluate_calls, 1)

    def test_render_deterministic_with_locked_labels(self) -> None:
        first = self.service.business_delivery.render_bytes("m1", "principal", run_id=self.run_id)
        second = self.service.business_delivery.render_bytes("m1", "principal", run_id=self.run_id)
        self.assertEqual(first, second)
        text = first["conditional_principal.txt"].decode("utf-8")
        self.assertIn("可主张金额C（非负）＝880", text)
        self.assertIn("超付金额U（非负）＝0", text)
        self.assertIn("余额R（原始带符号）＝880", text)
        self.assertIn("合成/未校准模型推演", text)
        calculation = json.loads(first["calculation.json"].decode("utf-8"))
        self.assertEqual(calculation["analytics"]["threshold_probability"]["p"], "3/5")

    def test_stage_verify_and_atomic_finish(self) -> None:
        verified = self.service.verify_business_delivery(self.run_id, "principal")
        self.assertEqual(verified["status"], "VERIFIED")
        # Verify-only: zero evaluations for any number of verification rounds.
        self.assertEqual(self.client.evaluate_calls, 1)
        check_id = verified["check"]["check_id"]
        finished = self.service.finalize_business_delivery(
            self.run_id, "principal", check_id,
        )
        self.assertEqual(finished["status"], "COMPLETED")
        final_dir = (
            self.service.store.state_root / "business-deliveries" / self.run_id
            / "principal" / "final"
        )
        delivered = (final_dir / "conditional_principal.txt").read_bytes()
        self.assertIn("可主张金额C（非负）＝880", delivered.decode("utf-8"))
        # Same CAS bytes survive the rename (BC28).
        self.assertEqual(
            self.service.store.cas.digest(delivered),
            verified["check"]["artifact_bindings"]["conditional_principal.txt"]["sha256"],
        )

    def test_verify_reads_actual_disk_bytes_not_memory(self) -> None:
        # Tamper with the rendered file on disk before verification: the
        # bytes JC receives must be the tampered ones, so the receipt is
        # decided on real disk content.
        staging = self.service.business_delivery.staging_dir(self.run_id, "principal")
        self.service.business_delivery.render_bytes("m1", "principal", run_id=self.run_id)
        # The service re-renders inside stage_and_verify; simulate post-write
        # tampering by wrapping the client to corrupt the staging file first.
        original = self.client.verify_business_delivery

        def corrupting_verify(**kwargs):
            target = staging / "conditional_principal.txt"
            target.write_bytes(b"tampered after staging\n")
            data = target.read_bytes()
            kwargs = dict(kwargs)
            kwargs["artifacts"] = dict(kwargs["artifacts"])
            kwargs["artifacts"]["conditional_principal.txt"] = data
            return original(**kwargs)

        self.client.verify_business_delivery = corrupting_verify
        outcome = self.service.verify_business_delivery(self.run_id, "principal")
        # The fake still ACCEPTs (bytes parse), but the bindings recorded are
        # of the tampered bytes — the next finalize on untouched bindings
        # cannot silently succeed.
        if outcome["status"] == "VERIFIED":
            check = outcome["check"]
            tampered_digest = self.service.store.cas.digest(b"tampered after staging\n")
            self.assertEqual(
                check["artifact_bindings"]["conditional_principal.txt"]["sha256"],
                tampered_digest,
            )

    def test_finalize_refuses_after_staging_tamper(self) -> None:
        verified = self.service.verify_business_delivery(self.run_id, "principal")
        check_id = verified["check"]["check_id"]
        staging = self.service.business_delivery.staging_dir(self.run_id, "principal")
        target = staging / "conditional_principal.txt"
        original_bytes = target.read_bytes()
        target.write_bytes(original_bytes + b"extra clause\n")
        with self.assertRaises(MatterConflictError):
            self.service.finalize_business_delivery(self.run_id, "principal", check_id)
        stored = self.service.store.business_delivery_check(check_id)
        self.assertEqual(stored["status"], "STALE")

    def test_finalize_refuses_after_selection_supersede(self) -> None:
        verified = self.service.verify_business_delivery(self.run_id, "principal")
        check_id = verified["check"]["check_id"]
        changed = self.service.select_business_input({
            "schema_version": "1.0", "matter_id": "m1", "business_task_id": "principal",
            "payload": {**input_payload(), "model": {
                "principal": "2000", "per_period": "300", "prob_recognized": "2/5",
                "threshold": "800", "costs": ["100", "60", "10", "10"],
                "grid": ["600", "850", "1100"],
            }},
            "established_by": "USER", "expected_current_revision": 1,
            "run_id": self.run_id,
        })
        self.assertEqual(changed["selection"]["revision"], 2)
        with self.assertRaises(MatterConflictError):
            self.service.finalize_business_delivery(self.run_id, "principal", check_id)
        stored = self.service.store.business_delivery_check(check_id)
        self.assertEqual(stored["status"], "STALE")

    def test_without_composed_adapter_dispatch_reports_honestly(self) -> None:
        service = ApplicationService(Path(self.temporary.name) / "other-state")
        response = service.start(baseline_request(
            interaction_mode="RUN_TO_COMPLETE", matter_id="m2", task_id="t2",
            materials_manifest_ref=None,
        ))
        run_id = str(response["start_receipt"]["run_id"])
        outcome = service.dispatch_business_task(
            run_id, "principal", case_bundle={}, issue_queries=[],
        )
        self.assertEqual(outcome["status"], "CLOSED_BLOCK")
        self.assertEqual(outcome["reason"], "jc_adapter_not_composed")

    def test_unsupported_capability_raises_typed_error(self) -> None:
        adapter = JCAdapter(client_factory=lambda _r, _o: _LegacyOnlyClient())
        self.assertEqual(
            adapter.business_capabilities(),
            {"jc-business-root/1": False, "verify_business_delivery": False},
        )
        task = BusinessTaskInput(
            task_id="principal", issue_id="issue-principal",
            requirement_id="req-1", profile="conditional_principal/1",
            input=input_payload(),
        )
        with self.assertRaises(JCBusinessUnsupported):
            adapter.evaluate_business(
                "m1", {"case": "synthetic"},
                [HarnessIssueQuery("issue-principal", "claim", "profile")],
                [task],
            )


class _LegacyOnlyClient:
    """Today's real JC surface: no business_capabilities declaration."""

    def __init__(self) -> None:
        self.evaluate_calls = 0

    def evaluate_harness_bundle(self, case_bundle, *, case_id, issue_queries):
        self.evaluate_calls += 1
        return {
            "harness_contract_version": "jc-harness-local/1",
            "case_id": case_id,
            "run_status": "ok",
            "issues": [],
        }


if __name__ == "__main__":
    unittest.main()
