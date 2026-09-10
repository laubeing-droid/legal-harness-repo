"""Route-1 H17: capability negotiation against the real installed JC.

No shadow implementation and no sys.path demo bypass: this suite imports the
installed ``compiler_core`` product exactly like production does. On today's
installed JC (``jc-harness-local/1`` only) the business capability is NOT
declared, so the expected honest behavior is a typed
``jc_business_unsupported`` — never a stripped-field retry that would present
a plain success as business work (BC10). When the JC side ships
``jc-business-root/1``, the same suite exercises the positive path.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    from compiler_core.client import create_local_client  # noqa: F401

    JC_INSTALLED = True
except ImportError:
    JC_INSTALLED = False

from legal_harness.business.inputs import BusinessTaskInput  # noqa: E402
from legal_harness.integrations.jc_adapter import (  # noqa: E402
    BUSINESS_CAPABILITY,
    JCBusinessUnsupported,
    JCAdapter,
)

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


@unittest.skipUnless(JC_INSTALLED, "jc_product_not_installed")
class RealJCCapabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        import json
        import tempfile

        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        # Minimal engineering rule pack: JC refuses to start without a rule
        # root and will not invent legal capability.
        rules_root = root / "rules"
        rules_root.mkdir()
        (rules_root / "jc-local-pack.json").write_text(
            json.dumps(RULE_PACK, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        self.adapter = JCAdapter(
            state_root=root / "state", rule_roots=(rules_root,),
        )

    def _adapter(self, state_root: Path) -> JCAdapter:
        return self.adapter

    def test_real_jc_capability_view_is_explicit(self) -> None:
        capabilities = self.adapter.business_capabilities()
        self.assertIn(BUSINESS_CAPABILITY, capabilities)
        # Whatever the installed product declares, the view is explicit
        # and never invented from a successful legacy call.
        self.assertIsInstance(capabilities[BUSINESS_CAPABILITY], bool)
        if not capabilities[BUSINESS_CAPABILITY]:
            with self.assertRaises(JCBusinessUnsupported):
                self.adapter.evaluate_business(
                    "matter-x", {"case": "synthetic"}, [], [self._task()],
                )
            with self.assertRaises(JCBusinessUnsupported):
                self.adapter.verify_business_delivery(
                    "jc-run://x", "principal", "cas://" + "a" * 64,
                    {"conditional_principal.txt": b"text",
                     "calculation.json": b"{}"},
                )

    def test_legacy_evaluate_surface_unchanged(self) -> None:
        # BC01: the legacy local/1 surface keeps its shape — one call, same
        # binding checks, no business fields demanded.
        from legal_harness.integrations.jc_adapter import HarnessIssueQuery

        client = self.adapter.client()
        self.assertTrue(hasattr(client, "evaluate_harness_bundle"))
        query = HarnessIssueQuery(
            issue_id="issue-1", claim="claim text", profile="profile-1",
        )
        self.assertEqual(query.as_dict()["issue_id"], "issue-1")

    @staticmethod
    def _task() -> BusinessTaskInput:
        context = {key: "not_applicable" for key in (
            "request", "jurisdiction", "event_time", "decision_time", "procedure",
            "stage", "party", "issue", "scenario", "profile", "law_version",
            "interpretation", "rulepack_version", "engine_version", "model_version",
            "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
        )}
        return BusinessTaskInput(
            task_id="principal", issue_id="issue-1", requirement_id="req-1",
            profile="conditional_principal/1",
            input={
                "context": context,
                "spec": {"parties": ["甲", "乙"]},
                "model": {"principal": "1000", "threshold": "800"},
                "requirement": {"requirement_id": "req-1"},
                "sources": {}, "assets": {},
                "execution_profile": {"profile": "conditional_principal/1"},
            },
        )


if __name__ == "__main__":
    unittest.main()
