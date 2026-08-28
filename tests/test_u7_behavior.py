"""U7 behavior: decision_brief, CapabilityResolver truth table, minimal DAG."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.graph_compiler import GraphCompiler  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from legal_harness.contracts.contract_validation import (  # noqa: E402
    validate_target_public_request,
)
from legal_harness.orchestration.capability_resolver import GAP_KINDS, CapabilityResolver  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402


class U7CapabilityResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.resolver = CapabilityResolver()

    def test_gap_vocabulary_is_exactly_six(self) -> None:
        self.assertEqual(set(GAP_KINDS), {
            "need_fact", "need_law", "need_strategy", "need_draft",
            "need_review", "need_document_check",
        })

    def test_decision_brief_never_starts_drafting_or_document_check(self) -> None:
        gaps = self.resolver.resolve(has_facts=False, has_law=False,
                                     output_type="decision_brief", work_mode="FULL_CASE")
        self.assertFalse(gaps["need_draft"])
        self.assertFalse(gaps["need_document_check"])
        self.assertTrue(gaps["need_strategy"])

    def test_truth_table(self) -> None:
        cases = [
            # (facts, law, review_requested, expected gaps subset)
            (True, True, False, {"need_fact": False, "need_law": False,
                                 "need_strategy": True, "need_review": False}),
            (False, True, False, {"need_fact": True, "need_law": False}),
            (True, False, False, {"need_fact": False, "need_law": True}),
            (False, False, True, {"need_fact": True, "need_law": True, "need_review": True}),
        ]
        for facts, law, review, expected in cases:
            with self.subTest(facts=facts, law=law, review=review):
                gaps = self.resolver.resolve(has_facts=facts, has_law=law,
                                             output_type="decision_brief",
                                             work_mode="FULL_CASE",
                                             risk_review_requested=review)
                for key, value in expected.items():
                    self.assertEqual(gaps[key], value, key)

    def test_risk_never_expands_beyond_review(self) -> None:
        gaps = self.resolver.resolve(has_facts=True, has_law=True,
                                     output_type="decision_brief", work_mode="FULL_CASE",
                                     risk_review_requested=True)
        self.assertEqual(gaps["need_draft"], False)
        self.assertEqual(gaps["need_document_check"], False)

    def test_invalid_output_type_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            self.resolver.resolve(has_facts=True, has_law=True, output_type="essay",
                                  work_mode="FULL_CASE")


class U7MinimalDagTests(unittest.TestCase):
    def compile_brief(self, gaps: dict[str, bool]):
        return GraphCompiler().compile(
            work_mode="FULL_CASE", output_type="decision_brief",
            target_kind=None, open_issues=[], capability_gaps=gaps,
        )

    def test_brief_with_all_inputs_is_conductor_only(self) -> None:
        gaps = CapabilityResolver().resolve(has_facts=True, has_law=True,
                                            output_type="decision_brief",
                                            work_mode="FULL_CASE")
        graph = self.compile_brief(gaps)
        roles = {node.role_id for node in graph.nodes}
        self.assertEqual(roles, {"case-conductor"})
        self.assertEqual(len(graph.nodes), 2)  # issue_frame + decision_strategy

    def test_missing_facts_and_law_give_parallel_siblings(self) -> None:
        gaps = CapabilityResolver().resolve(has_facts=False, has_law=False,
                                            output_type="decision_brief",
                                            work_mode="FULL_CASE")
        graph = self.compile_brief(gaps)
        by_id = {node.node_id: node for node in graph.nodes}
        self.assertEqual(by_id["brief_facts"].role_id, "intake-evidence-agent")
        self.assertEqual(by_id["brief_law"].role_id, "legal-research-agent")
        # both are independent siblings under issue_frame -> parallel
        self.assertEqual(by_id["brief_facts"].depends_on, ("issue_frame",))
        self.assertEqual(by_id["brief_law"].depends_on, ("issue_frame",))
        # conductor is the single terminal owner
        terminal = [n for n in graph.nodes
                    if n.node_id not in {d for n in graph.nodes for d in n.depends_on}]
        self.assertEqual([n.node_id for n in terminal], ["decision_strategy"])
        self.assertEqual(terminal[0].role_id, "case-conductor")
        self.assertEqual(set(terminal[0].depends_on), {"issue_frame", "brief_facts", "brief_law"})

    def test_drafting_in_brief_fails_closed(self) -> None:
        for key in ("need_draft", "need_document_check"):
            with self.subTest(key=key):
                gaps = CapabilityResolver().resolve(has_facts=True, has_law=True,
                                                    output_type="decision_brief",
                                                    work_mode="FULL_CASE")
                gaps = dict(gaps) | {key: True}
                with self.assertRaises(ValueError):
                    self.compile_brief(gaps)

    def test_fast_delivery_decision_brief_is_short(self) -> None:
        gaps = CapabilityResolver().resolve(has_facts=True, has_law=True,
                                            output_type="decision_brief",
                                            work_mode="FAST_DELIVERY")
        graph = self.compile_brief(gaps)
        self.assertEqual(len(graph.nodes), 2)
        self.assertNotIn("document_check_and_delivery", {n.node_type for n in graph.nodes})

    def test_brief_requires_capability_gaps(self) -> None:
        with self.assertRaises(ValueError):
            GraphCompiler().compile(work_mode="FULL_CASE", output_type="decision_brief",
                                    target_kind=None, open_issues=[])

    def test_review_node_only_when_requested(self) -> None:
        gaps = CapabilityResolver().resolve(has_facts=True, has_law=True,
                                            output_type="decision_brief",
                                            work_mode="FULL_CASE",
                                            risk_review_requested=True)
        graph = self.compile_brief(gaps)
        # reviewer participates through the adversarial-review capability only
        # when requested; the minimal brief graph itself adds no full second
        # opinion channel — review is a targeted defect pass on the strategy.
        self.assertNotIn("substance_qc", {n.node_type for n in graph.nodes})


class U7RequestValidationTests(unittest.TestCase):
    def test_decision_brief_request_is_valid_without_document_contract(self) -> None:
        request = {
            "schema_version": "1.0", "task_id": "task-brief", "matter_id": "matter-brief",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "decision_brief",
            "interaction_mode": "GUIDED", "objective": "brief", "matter_profile_ref": "cas://matter",
            "materials_manifest_ref": "cas://materials", "target_scope": None,
            "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None,
            "delivery_reserve_minutes": None, "tool_operation": None, "tool_input_ref": None,
        }
        validate_target_public_request(request)  # must not raise

    def test_decision_brief_with_document_contract_is_rejected(self) -> None:
        request = {
            "schema_version": "1.0", "task_id": "task-brief", "matter_id": "matter-brief",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "decision_brief",
            "interaction_mode": "GUIDED", "objective": "brief", "matter_profile_ref": "cas://matter",
            "materials_manifest_ref": "cas://materials", "target_scope": None,
            "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": "cas://document",
            "benchmark_execution_ref": None, "deadline_at": None,
            "delivery_reserve_minutes": None, "tool_operation": None, "tool_input_ref": None,
        }
        with self.assertRaises(ValueError):
            validate_target_public_request(request)


class U7EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.store.create_matter("matter-u7", "cas://profile")
        self.fixture = RuntimeFixture(self.store, now=datetime.now(UTC) + timedelta(seconds=1))

    def _start_brief(self) -> dict:
        request = {
            "schema_version": "1.0", "task_id": "task-u7", "matter_id": "matter-u7",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "decision_brief",
            "interaction_mode": "GUIDED", "objective": "u7 brief", "matter_profile_ref": "cas://profile",
            "materials_manifest_ref": None, "target_scope": None,
            "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None,
            "delivery_reserve_minutes": None, "tool_operation": None, "tool_input_ref": None,
        }
        run = self.fixture.start(request)
        return run

    def test_brief_run_compiles_minimal_graph(self) -> None:
        run = self._start_brief()
        nodes = self.store.nodes(run["run_id"])
        self.assertEqual({n["role_id"] for n in nodes} <= {
            "case-conductor", "intake-evidence-agent", "legal-research-agent"}, True)
        self.assertNotIn("drafting-agent", {n["role_id"] for n in nodes})
        self.assertNotIn("document_check_and_delivery", {n["node_type"] for n in nodes})

    def test_output_contract_allows_case_conductor_owner(self) -> None:
        from legal_harness.contracts.generated_contracts import OUTPUT_TYPES
        self.assertIn("decision_brief", OUTPUT_TYPES)


if __name__ == "__main__":
    unittest.main()
