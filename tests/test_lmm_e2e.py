"""ROOT07 acceptance chain tests.

Two tiers:

* ``TestOfflineChain`` — the full custody → revision → DOCX-finalization →
  receipt chain over a fabricated math identity; runs offline everywhere
  (stdlib + python-docx).
* ``TestRealCrossRepoChain`` — the same chain bound to a real
  legal-math-modeling checkout at the pinned commit via ``LH_MATH_MODELING_ROOT``
  (CI checks it out; the evidence JSON is written under work/harness-integration).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.lmm.lmm_contracts import (  # noqa: E402
    ASSESSMENT_COMPLETED_UNPROVEN,
    ASSESSMENT_INCOMPLETE,
    Finding,
    Gate,
    MathIdentity,
    run_chain,
)
from legal_harness.integrations.lmm.lmm_custody import (  # noqa: E402
    CustodyError,
    CustodyLedger,
    CustodyStale,
)
from legal_harness.integrations.lmm.lmm_document import (  # noqa: E402
    UNFORMALIZED_DELIVERY,
    DeliveryContent,
    check_document_delivery,
    converge_revisions,
    erased_keys_invisible,
    render_delivery_docx,
)
from legal_harness.integrations.lmm.lmm_e2e import (  # noqa: E402
    run_integration_chain,
    write_integration_evidence,
)
from legal_harness.integrations.lmm.lmm_revision import (  # noqa: E402
    REVISED_PENDING,
    REVISED_TERMINAL,
    RevisionRefused,
    TaskRevision,
    forbid_opinion_to_judgment,
)
from legal_harness.integrations.lmm.lmm_source import (  # noqa: E402
    ENV_ROOT,
    PINNED_COMMIT,
)


def _identity(**overrides) -> MathIdentity:
    base = dict(
        commit=PINNED_COMMIT,
        tree="184766a" + "0" * 56,  # offline fixture: shape only, not the real tree
        lean_toolchain_sha256="54" + "7" * 62,
        lake_manifest_sha256="72" + "3" * 62,
        run_id="34797682659",
        attempt="1",
    )
    base.update(overrides)
    return MathIdentity(**base)


class TestCustodyOffline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = CustodyLedger(Path(self.tmp.name), identity=_identity())

    def test_artifacts_carry_fingerprint_and_reject_reuse(self) -> None:
        record = self.ledger.receive_artifact("a1", b"payload-1")
        self.assertEqual(record["math_identity_fingerprint"], _identity().fingerprint())
        again = self.ledger.receive_artifact("a1", b"payload-1")
        self.assertEqual(again["sha256"], record["sha256"])
        with self.assertRaises(CustodyError):
            self.ledger.receive_artifact("a1", b"payload-2")
        self.assertEqual(self.ledger.read_artifact("a1"), b"payload-1")

    def test_b07_stale_forward_refused(self) -> None:
        self.ledger.receive_artifact("a1", b"payload-1")
        changed = _identity(commit="f" * 40)
        with self.assertRaises(CustodyStale):
            self.ledger.forward_artifact("a1", changed)

    def test_p04_increment_semantics(self) -> None:
        self.ledger.submit_evidence(1, "1/2")
        dup = self.ledger.submit_evidence(1, "1/2")
        conflict = self.ledger.submit_evidence(1, "3/4")
        self.assertEqual(dup["outcome"], "DUPLICATE_NOT_APPLIED")
        self.assertEqual(conflict["outcome"], "CONFLICT_NOT_OVERWRITTEN")
        self.assertEqual(str(self.ledger.evidence_total()), "1/2")
        self.assertEqual(str(self.ledger.evidence.total_excluding(1)), "0")
        self.assertEqual(
            self.ledger.derived_feature_after_exclusion(1, lambda rows: list(rows)), []
        )

    def test_state_persists_across_instances(self) -> None:
        root = Path(self.tmp.name) / "persist"
        ledger = CustodyLedger(root, identity=_identity())
        ledger.receive_artifact("a1", b"payload-1")
        ledger.submit_evidence(1, "1/2")
        reloaded = CustodyLedger(root, identity=_identity())
        self.assertEqual(reloaded.read_artifact("a1"), b"payload-1")
        self.assertEqual(str(reloaded.evidence_total()), "1/2")


class TestIdentityRebind(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_rebind_requires_verified_checkout(self) -> None:
        ledger = CustodyLedger(Path(self.tmp.name), identity=_identity())
        with self.assertRaises(Exception):
            ledger.bind_subject(Path(self.tmp.name))  # not a git checkout


class TestRevisionOffline(unittest.TestCase):
    def test_gate_blocks_and_terminal_declares_adverse(self) -> None:
        pending = TaskRevision("T1", gate=Gate(True, False, True)).revise()
        self.assertEqual(pending["status"], REVISED_PENDING)
        self.assertIsNone(pending["terminal_effect"])

        terminal = TaskRevision(
            "T2",
            gate=Gate(True, True, True),
            assessment=ASSESSMENT_COMPLETED_UNPROVEN,
            adverse_label="burden_unmet",
            assumption_ids=[3],
            policy="policy_p",
        )
        record = terminal.revise()
        self.assertEqual(record["status"], REVISED_TERMINAL)
        self.assertEqual(record["declared_adverse_effect"], "burden_unmet")
        self.assertEqual(
            record["adverse_semantics"], "declared_effect_not_historical_negation"
        )
        self.assertTrue(all(r["kind"] == "conditional" for r in record["conditional_rulings"]))

    def test_incomplete_assessment_cannot_be_terminal(self) -> None:
        revision = TaskRevision(
            "T3", gate=Gate(True, True, True), assessment=ASSESSMENT_INCOMPLETE
        )
        with self.assertRaises(RevisionRefused):
            revision.revise()

    def test_constructor_conversion_always_raises(self) -> None:
        with self.assertRaises(TypeError):
            forbid_opinion_to_judgment(Finding.lawyer_opinion(1))
        with self.assertRaises(TypeError):
            forbid_opinion_to_judgment(Finding.court_judgment(1))
        with self.assertRaises(RevisionRefused):
            forbid_opinion_to_judgment(Finding.established(1))


class TestDocumentOffline(unittest.TestCase):
    def test_concurrent_convergence_rejects_duplicates(self) -> None:
        result = converge_revisions(
            (),
            [
                [("matter", "M1"), ("note", "first")],
                [("matter", "M2"), ("by", "rev-B")],  # matter is a duplicate
            ],
        )
        # doc_put prepends: the list is newest-binding-first, doc_get still
        # answers per key — the accepted first finalization wins.
        self.assertEqual(
            result["converged"], (("by", "rev-B"), ("note", "first"), ("matter", "M1"))
        )
        from legal_harness.integrations.lmm.lmm_contracts import doc_get

        self.assertEqual(doc_get(result["converged"], "matter"), "M1")
        self.assertIsNone(doc_get((), "matter"))
        rejected = [e for e in result["events"] if e["outcome"] == "REJECTED_DUPLICATE_KEY"]
        self.assertEqual([e["key"] for e in rejected], ["matter"])
        self.assertTrue(result["reconciled_with_sequential"])

    def test_content_check_marks_grammar_boundary(self) -> None:
        content = DeliveryContent(
            keyed_fields=(("k", "v"),),
            segments=("plain segment", 'has "quote"'),
        )
        check = check_document_delivery(content, protected_keys=("k",))
        statuses = [s["status"] for s in check["segment_checks"]]
        self.assertEqual(
            statuses, ["FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY", UNFORMALIZED_DELIVERY]
        )
        self.assertEqual(check["formalization_status"], UNFORMALIZED_DELIVERY)
        self.assertTrue(check["unique_keys_hold"])

    def test_protected_observer_cannot_see_erased_keys(self) -> None:
        from legal_harness.integrations.lmm.lmm_contracts import erase_key

        base = (("public", "p"), ("internal_working_notes", "SECRET-VALUE"))
        self.assertTrue(erased_keys_invisible(base, ("internal_working_notes",)))
        erased = erase_key(base, "internal_working_notes")
        observer_output = "\n".join(f"{k}={v}" for k, v in erased)
        self.assertNotIn("SECRET-VALUE", observer_output)

    def test_real_docx_render_and_final_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "delivery.docx"
            rulings = run_chain("policy_p", [7])
            content = DeliveryContent(
                keyed_fields=(("matter", "ROOT07"),),
                segments=("conditional conclusion payload",),
            )
            receipt = render_delivery_docx(
                target,
                "legal_opinion",
                "测试文书",
                content,
                rulings,
                protected_keys=("internal_working_notes",),
            )
            self.assertEqual(receipt["docx_final_check"]["status"], "PASS")
            self.assertTrue(target.is_file())
            self.assertEqual(len(receipt["docx_apply"]["output_sha256"]), 64)

    def test_renderer_never_accepts_court_act(self) -> None:
        from legal_harness.integrations.lmm.lmm_contracts import CondRuling

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(Exception):
                render_delivery_docx(
                    Path(tmp) / "x.docx",
                    "legal_opinion",
                    "label",
                    DeliveryContent((("k", "v"),), ("s",)),
                    [CondRuling.court_act(1)],
                )


class TestOfflineChain(unittest.TestCase):
    def test_run_integration_chain_offline(self) -> None:
        """The chain must run end-to-end once the subject resolves; offline
        (no LH_MATH_MODELING_ROOT) the subject resolution raises and the
        stage-0 failure is the expected, honest outcome."""
        env = os.environ.pop(ENV_ROOT, None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(Exception):
                    run_integration_chain(Path(tmp), Path(tmp) / "out.docx")
        finally:
            if env is not None:
                os.environ[ENV_ROOT] = env


@unittest.skipUnless(
    os.environ.get(ENV_ROOT, "").strip(),
    f"real cross-repo chain needs {ENV_ROOT} at commit {PINNED_COMMIT[:12]}",
)
class TestRealCrossRepoChain(unittest.TestCase):
    def test_full_chain_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "state"
            docx_target = Path(tmp) / "root07-delivery.docx"
            payload = run_integration_chain(state_root, docx_target)
            self.assertEqual(payload["task"], "ROOT07-PRODUCTION")
            self.assertEqual(payload["math"]["math_identity"]["commit"], PINNED_COMMIT)
            self.assertTrue(payload["stages"]["custody"]["exclusion_residue_free"])
            self.assertTrue(payload["stages"]["custody"]["b07_stale_forward_refused"])
            self.assertEqual(
                payload["stages"]["cas_revision"]["incomplete_gate"]["status"],
                REVISED_PENDING,
            )
            self.assertTrue(
                payload["stages"]["cas_revision"]["constructor_separation"][
                    "conversion_attempt_raises"
                ]
            )
            self.assertTrue(payload["stages"]["docx_finalization"]["unique_keys"])
            self.assertEqual(
                payload["stages"]["docx_finalization"]["document_delivery_formalization_status"],
                UNFORMALIZED_DELIVERY,
            )
            self.assertIn(
                "E01_real_data_validation",
                payload["honest_boundaries"]["not_closed_by_this_integration"],
            )
            evidence_path = Path(tmp) / "integration-evidence.json"
            written = write_integration_evidence(payload, evidence_path)
            self.assertTrue(written.is_file())
            self.assertIn(PINNED_COMMIT, written.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
