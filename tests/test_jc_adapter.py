"""SPLIT-LOCAL-3 §10 + appendix: JC consumer adapter and marked test double."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.jc_adapter import (  # noqa: E402
    JC_CONTRACT_VERSION,
    JCAdapter,
    JCPolicyError,
    JCTestDouble,
    HarnessIssueQuery,
)


class RecordingClient:
    """Shape-only stand-in used to observe the adapter's single call."""

    calls: list[dict] = []

    def evaluate_harness_bundle(self, case_bundle, *, case_id, issue_queries):
        self.calls.append({
            "case_bundle": case_bundle, "case_id": case_id,
            "issue_queries": issue_queries,
        })
        return {
            "harness_contract_version": JC_CONTRACT_VERSION,
            "case_id": case_id, "run_status": "completed",
            "issues": [], "execution_mode": "local",
            "signature_status": "not_used",
        }


class JCAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.client = RecordingClient()
        self.adapter = JCAdapter(
            state_root=Path(self.temporary.name),
            client_factory=lambda _root, _roots: self.client,
        )
        self.queries = [HarnessIssueQuery("issue-1", "claim-a", "grounded")]

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_one_call_one_evaluation_with_case_binding(self) -> None:
        result = self.adapter.evaluate("matter-1", {"facts": []}, self.queries)
        self.assertEqual(result["case_id"], "matter-1")
        self.assertEqual(len(self.client.calls), 1)
        call = self.client.calls[0]
        self.assertEqual(call["case_id"], "matter-1")
        self.assertEqual(call["issue_queries"], [{
            "issue_id": "issue-1", "claim": "claim-a", "profile": "grounded",
            "excluded_branch_reasons": [],
        }])

    def test_contract_version_and_case_binding_are_enforced(self) -> None:
        with self.assertRaisesRegex(JCPolicyError, "contract_version"):
            JCAdapter(client_factory=lambda *_: type("C", (), {"evaluate_harness_bundle": staticmethod(
                lambda bundle, *, case_id, issue_queries: {
                    "harness_contract_version": "other/9", "case_id": case_id,
                })})()).evaluate("matter-1", {}, self.queries)
        with self.assertRaisesRegex(JCPolicyError, "case_binding"):
            JCAdapter(client_factory=lambda *_: type("C", (), {"evaluate_harness_bundle": staticmethod(
                lambda bundle, *, case_id, issue_queries: {
                    "harness_contract_version": JC_CONTRACT_VERSION, "case_id": "other",
                })})()).evaluate("matter-1", {}, self.queries)

    def test_issue_queries_validated(self) -> None:
        with self.assertRaisesRegex(JCPolicyError, "issue_queries_required"):
            self.adapter.evaluate("matter-1", {}, [])
        duplicate = [*self.queries, HarnessIssueQuery("issue-1", "claim-b", "grounded")]
        with self.assertRaisesRegex(JCPolicyError, "duplicate"):
            self.adapter.evaluate("matter-1", {}, duplicate)

    def test_test_double_is_explicitly_marked_and_incomplete(self) -> None:
        try:
            from compiler_core.client import create_local_client  # noqa: F401
        except ImportError:
            pass
        else:
            # The real JC contract interface is installed on this machine, and
            # the double refuses to exist beside it (anti-staleness policy) —
            # exactly the behavior under test. Its shape checks only run where
            # the real interface is absent.
            with self.assertRaisesRegex(JCPolicyError, "test_double_refused_with_real_contract"):
                JCTestDouble()
            self.skipTest("real compiler_core contract installed; test double refused by policy")
        double = JCTestDouble()
        result = double.evaluate_harness_bundle(
            {"facts": [1]}, case_id="matter-1",
            issue_queries=[{
                "issue_id": "i-1", "claim": "c", "profile": "grounded",
                "excluded_branch_reasons": [],
            }],
        )
        self.assertEqual(result["run_status"], "TEST_DOUBLE_ONLY_SHAPE_CHECK")
        self.assertTrue(result["test_double"])
        self.assertEqual(result["execution_mode"], "TEST-DOUBLE")
        self.assertEqual(result["issues"][0]["status"], "incomplete")
        self.assertEqual(result["horn"]["mode"], "not_run")
        with self.assertRaisesRegex(JCPolicyError, "shape"):
            double.evaluate_harness_bundle(
                {}, case_id="matter-1",
                issue_queries=[{"issue_id": "i-1"}],
            )


if __name__ == "__main__":
    unittest.main()
