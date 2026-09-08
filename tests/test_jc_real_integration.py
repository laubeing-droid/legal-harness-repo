"""SPLIT-LOCAL-3 H6: the REAL JC product through this repo's consumer adapter.

The rule pack below is engineering-test material from the JC side's own
sample (clearly marked synthetic): it demonstrates the interface, not a
Chinese-law capability. Everything else is the real chain — no keys, no
activation, one evaluation per call, per-issue results bound to our matter.
Runs only where compiler_core is installed; elsewhere it skips.
"""

from __future__ import annotations

import json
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

try:
    from compiler_core.client import create_local_client  # noqa: F401

    JC_INSTALLED = True
except ImportError:  # pragma: no cover - machines without the JC product
    JC_INSTALLED = False


RULE_PACK = {
    "schema_version": "jc/local-pack/1.0",
    "pack_version": "1.0.0",
    "sources": [
        {
            "source_id": "engineering-test-statute",
            "jurisdiction": "TEST",
            "authority_tier": "official_first_party",
            "issuer": "Engineering Test Authority",
            "title": "engineering-test-statute",
            "publication_time": "2020-01-01T00:00:00Z",
            "effective_from": "2020-01-01T00:00:00Z",
            "retrieved_at": "2026-08-01T00:00:00Z",
            "locator": {
                "kind": "uri", "value": "example.invalid/engineering-test",
                "page": None, "span_start": None, "span_end": None,
            },
            "content": (
                "工程测试规则文本：仅用于接口验证，不构成任何法律依据。"
                "第一条 设 X 前提成立则义务适用。"
                "第二条 设 例外前提成立则第一条被例外攻击。"
            ),
            "structure_sections": ["第一条", "第二条"],
        },
    ],
    "rules": [
        {
            "rule_id": "sample-base", "jurisdiction": "TEST",
            "governing_law": "engineering-test-statute",
            "source_id": "engineering-test-statute", "modality": "OBLIGATION",
            "premises": [{"fact_key": "sample.contract-signed", "required": True}],
            "conclusion": {"value": "applies"},
            "effective_from": "2020-01-01T00:00:00Z",
        },
        {
            "rule_id": "sample-exception", "jurisdiction": "TEST",
            "governing_law": "engineering-test-statute",
            "source_id": "engineering-test-statute", "modality": "OBLIGATION",
            "premises": [{"fact_key": "sample.statute-exception", "required": True}],
            "conclusion": {"value": "exception-applies"},
            "exceptions": [{
                "target": "sample-base",
                "condition_fact_key": "sample.statute-exception",
            }],
            "effective_from": "2020-01-01T00:00:00Z",
        },
    ],
}


@unittest.skipUnless(JC_INSTALLED, "JC product (compiler_core) not installed")
class RealJCIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        rules_root = self.root / "rules"
        rules_root.mkdir()
        (rules_root / "jc-local-pack.json").write_text(
            json.dumps(RULE_PACK, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        self.adapter = JCAdapter(
            state_root=self.root / "state", rule_roots=(rules_root,),
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_one_real_evaluation_per_issue_through_our_adapter(self) -> None:
        client = self.adapter.client()
        pack = client.local_pack()
        claims = {row["rule_id"]: row["claim"] for row in pack["rules"]}
        queries = [
            HarnessIssueQuery("issue-base", claims["sample-base"], "grounded"),
            HarnessIssueQuery("issue-exception", claims["sample-exception"], "grounded"),
        ]
        bundle = client.local_case_bundle(
            case_id="matter-h6",
            decision_time="2026-09-01T00:00:00Z",
            facts=[
                {"fact_key": "sample.contract-signed"},
                {"fact_key": "sample.statute-exception"},
            ],
            queries=[query.as_dict() for query in queries],
        )
        result = self.adapter.evaluate("matter-h6", bundle, queries)
        self.assertEqual(result["harness_contract_version"], JC_CONTRACT_VERSION)
        self.assertEqual(result["case_id"], "matter-h6")
        self.assertEqual(result["execution_mode"], "local")
        self.assertEqual(result["signature_status"], "not_used")
        self.assertEqual(result["evaluation_count"], 1)
        self.assertEqual(result["run_status"], "success")
        by_issue = {issue["issue_id"]: issue for issue in result["issues"]}
        self.assertEqual(set(by_issue), {"issue-base", "issue-exception"})
        # The exception is witnessed and accepted; the base rule stays
        # undecided-under-attack — consumed per issue, never flattened.
        self.assertTrue(by_issue["issue-exception"]["accepted"])
        self.assertTrue(by_issue["issue-exception"]["acceptance_witnesses"])
        self.assertEqual(by_issue["issue-base"]["conclusion_status"], "undecided")
        self.assertTrue(all(issue["mapping_complete"] for issue in by_issue.values()))

    def test_case_binding_rejects_cross_matter_reuse(self) -> None:
        client = self.adapter.client()
        pack = client.local_pack()
        claim = {row["rule_id"]: row["claim"] for row in pack["rules"]}["sample-base"]
        queries = [HarnessIssueQuery("issue-base", claim, "grounded")]
        bundle = client.local_case_bundle(
            case_id="matter-h6",
            decision_time="2026-09-01T00:00:00Z",
            facts=[{"fact_key": "sample.contract-signed"}],
            queries=[query.as_dict() for query in queries],
        )
        # JC itself rejects the scope mismatch loudly (the adapter adds its
        # own binding check behind it); the error surfaces, never a fake run.
        with self.assertRaisesRegex(Exception, "case scope|case_binding"):
            self.adapter.evaluate("matter-OTHER", bundle, queries)


@unittest.skipUnless(JC_INSTALLED, "JC product (compiler_core) not installed")
class TestDoubleExitTests(unittest.TestCase):
    def test_double_refuses_to_construct_once_real_contract_exists(self) -> None:
        # H6: the test double cannot linger in a final configuration — with
        # create_local_client importable it refuses to exist at all.
        with self.assertRaises(JCPolicyError):
            JCTestDouble()
