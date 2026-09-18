"""H-05: the math-contract pure checks are wired into the SOLE main chain.

Observability contract of these tests: spies (``wraps=``) only COUNT and
INSPECT calls — they never replace the real checks. A real case revision
(``ApplicationService.accept_host_result`` → ``MatterStore``) and a real
formal finalization (``ApplicationService.prepare_formal`` /
``commit_formal`` → ``FinalizationService``) must each reach the checks with
the real inputs/artifacts. ``lmm_e2e.run_integration_chain`` is NOT used as
an acceptance substitute here.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.application.service import ApplicationService  # noqa: E402
from legal_harness.finalization import FinalizationError, FinalizationService  # noqa: E402
from legal_harness.integrations.lmm import lmm_main_chain  # noqa: E402
from legal_harness.qc import QCService  # noqa: E402
from legal_harness.state.matter_store import MatterConflictError, MatterStore  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request  # noqa: E402

FORBIDDEN = ["h05-prior-client-marker"]


def claim(claim_id: str, source_ref: str) -> dict[str, object]:
    return {
        "schema_version": "1.0", "claim_id": claim_id, "claim_type": "fact",
        "proposition": "H-05 合成命题", "source_refs": [source_ref], "confidence": 0.8,
        "status": "OPEN",
    }


def business_payload(threshold: str = "800") -> dict[str, object]:
    context = {key: "not_applicable" for key in (
        "request", "jurisdiction", "event_time", "decision_time", "procedure",
        "stage", "party", "issue", "scenario", "profile", "law_version",
        "interpretation", "rulepack_version", "engine_version", "model_version",
        "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
    )}
    return {
        "context": context,
        "spec": {"parties": ["甲", "乙"]},
        "model": {"principal": "1000", "threshold": threshold},
        "requirement": {"requirement_id": "req-1"},
        "sources": {}, "assets": {},
        "execution_profile": {"profile": "conditional_principal/1"},
    }


class MainChainWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")
        self.store.create_matter("matter-h05", "cas://" + "a" * 64)
        self.runtime = RuntimeFixture(self.store)
        self.application = ApplicationService(
            self.store.state_root,
            event_importer_factory=lambda: self.runtime.importer,
        )

    def _start_fact_run(self) -> tuple[str, dict[str, object]]:
        request = baseline_request(
            matter_id="matter-h05", task_id="h05-facts", output_type="fact_inventory",
            objective="H-05 revision wiring", matter_profile_ref="cas://" + "a" * 64,
            materials_manifest_ref=None,
        )
        run = self.runtime.start(request)
        node = self.runtime.one_ready_node(run["run_id"])
        return run["run_id"], node

    def _result_with_claims(
        self, node: dict[str, object], claim_ids: list[str],
    ) -> dict[str, object]:
        artifact = self.store.cas.put_bytes(b"h05 accepted source")
        source = f"cas://{artifact['sha256']}"
        return {
            "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
            "role_contract_hash": node["role_contract_hash"],
            "artifacts": [str(artifact["sha256"])],
            "claims": [claim(claim_id, source) for claim_id in claim_ids],
            "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
            "open_gaps": [],
        }

    def _accept_via_public_entry(
        self, run_id: str, node: dict[str, object], result: dict[str, object],
    ) -> dict[str, object]:
        self.runtime.bind_required_outputs(run_id, result)
        dispatch = self.runtime.broker.prepare(run_id, str(node["node_id"]), input_refs=[])
        bundle = self.runtime.success_bundle(dispatch, result)
        return self.application.accept_host_result(bundle, result)

    # ------------------------------------------------------------------
    # Revision path: claim aggregation check reached with REAL claims
    # ------------------------------------------------------------------

    def test_public_revision_reaches_claim_aggregation_with_real_claims(self) -> None:
        run_id, node = self._start_fact_run()
        result = self._result_with_claims(node, ["claim-alpha", "claim-beta"])
        real = lmm_main_chain.check_claim_aggregation
        with patch(
            "legal_harness.integrations.lmm.lmm_main_chain.check_claim_aggregation",
            wraps=real,
        ) as spy:
            accepted = self._accept_via_public_entry(run_id, node, result)
        self.assertTrue(accepted.get("accepted"))
        # The check ran — inside the real revision — over the REAL claim set.
        self.assertGreaterEqual(spy.call_count, 1)
        observed = list(spy.call_args.args[0])
        self.assertIn("claim-alpha", observed)
        self.assertIn("claim-beta", observed)
        # Closed-field activity recorded in the same transaction: counts and
        # mirror names only, no claim content.
        with closing(self.store._connect()) as connection:
            rows = connection.execute(
                "SELECT payload_json FROM activities WHERE event_type='math_contract_check' "
                "AND run_id=? ORDER BY created_at",
                (run_id,),
            ).fetchall()
        self.assertTrue(rows)
        payload = json.loads(rows[-1]["payload_json"])
        self.assertEqual(payload["check"], "claim_aggregation_p04")
        self.assertEqual(payload["claim_count"], 2)
        self.assertTrue(payload["holds"])
        self.assertNotIn("claim-alpha", json.dumps(payload))

    def test_duplicate_claim_applied_once_and_conflict_refused(self) -> None:
        run_id, node = self._start_fact_run()
        first = self._result_with_claims(node, ["claim-dup"])
        self.assertTrue(self._accept_via_public_entry(run_id, node, first)["accepted"])
        # A second node resubmits the IDENTICAL claim: idempotent, applied once.
        node2 = self.runtime.one_ready_node(run_id)
        second = self._result_with_claims(node2, ["claim-dup"])
        self.assertTrue(self._accept_via_public_entry(run_id, node2, second)["accepted"])
        with closing(self.store._connect()) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM claims WHERE matter_id='matter-h05' AND claim_id='claim-dup'"
            ).fetchone()[0]
        self.assertEqual(count, 1)
        # A conflicting value under the bound id is refused — the original
        # stays intact (dedup_conflict_not_overwrite at the real revision).
        node3 = self.runtime.one_ready_node(run_id)
        conflict = self._result_with_claims(node3, ["claim-dup"])
        conflict["claims"][0]["proposition"] = "冲突改写"
        with self.assertRaises(MatterConflictError):
            self._accept_via_public_entry(run_id, node3, conflict)

    # ------------------------------------------------------------------
    # Formal path: delivery checks over the real fills + delivered file
    # ------------------------------------------------------------------

    def _formal_run(self, fills_items: list[str]) -> tuple[str, str]:
        request = baseline_request(
            matter_id="matter-h05", task_id="h05-formal", output_type="formal_document",
            objective="H-05 formal wiring", matter_profile_ref="cas://" + "a" * 64,
            materials_manifest_ref=None,
        )
        request["document_contract_ref"] = self.runtime.document_contract_ref()
        run = self.runtime.start(request)
        content = json.dumps({
            "正文": {"kind": "paragraphs", "items": fills_items, "style_id": "Normal"},
        }, ensure_ascii=False).encode("utf-8")
        artifact = f"cas://{self.store.cas.put_bytes(content)['sha256']}"

        def make_result(node: dict[str, object], _: bool) -> dict[str, object]:
            return {
                "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
                "role_contract_hash": node["role_contract_hash"],
                "artifacts": [artifact[6:]], "claims": [],
                "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
                "open_gaps": [],
            }

        self.runtime.complete_graph(run["run_id"], make_result)
        self.store.advance_round(run["run_id"])
        return run["run_id"], artifact

    def _qc_refs(self, run_id: str, artifact: str) -> list[str]:
        qc = QCService(self.store)
        return [
            f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]

    def test_public_formal_finalization_reaches_delivery_checks(self) -> None:
        run_id, artifact = self._formal_run(["事实与理由第一段", "事实与理由第二段"])
        refs = self._qc_refs(run_id, artifact)
        real_check = lmm_main_chain.check_formal_delivery
        real_bind = lmm_main_chain.verify_delivered_payloads
        with patch(
            "legal_harness.integrations.lmm.lmm_main_chain.check_formal_delivery",
            wraps=real_check,
        ) as check_spy, patch(
            "legal_harness.integrations.lmm.lmm_main_chain.verify_delivered_payloads",
            wraps=real_bind,
        ) as bind_spy:
            prepared = self.application.prepare_formal({
                "schema_version": "1.0", "run_id": run_id, "document_type": "complaint",
                "output_name": "h05-complaint.docx", "fills_ref": artifact,
                "qc_receipt_refs": refs, "forbidden_values": FORBIDDEN,
            })
            # The check ran over the REAL fills artifact of this run.
            self.assertGreaterEqual(check_spy.call_count, 1)
            checked_fills = check_spy.call_args.args[0]
            self.assertIn("正文", checked_fills)
            self.assertEqual(
                checked_fills["正文"]["items"], ["事实与理由第一段", "事实与理由第二段"],
            )
            committed = self.application.commit_formal({
                "schema_version": "1.0", "run_id": run_id, "forbidden_values": FORBIDDEN,
            })
        self.assertEqual(prepared["status"], "NEEDS_FINAL_CHECK")
        self.assertEqual(committed["status"], "PASS")
        # The delivered file was read back and every checked payload bound.
        self.assertGreaterEqual(bind_spy.call_count, 1)
        self.assertTrue(committed["payload_binding"]["holds"])
        self.assertEqual(committed["payload_binding"]["checked_payloads"], 2)
        self.assertEqual(self.store.run(run_id)["status"], "TERMINAL")

    def test_checked_payload_missing_from_delivery_refuses_commit(self) -> None:
        """Teeth check: a payload recorded as checked but silently dropped by
        the exporter cannot finalize (H-01 class defense at the public entry)."""
        run_id, artifact = self._formal_run(["应当交付的唯一段落"])
        refs = self._qc_refs(run_id, artifact)
        service = FinalizationService(self.store)
        prepared = service.prepare_formal(
            run_id, "complaint", "h05-teeth.docx", artifact,
            qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
        )
        staging = Path(prepared["staging_path"])
        manifest_path = staging.parent / "preparation.json"
        preparation = json.loads(manifest_path.read_text(encoding="utf-8"))
        # Forge a checked digest that the exporter never delivered.
        preparation["document_delivery_check"]["segment_checks"].append({
            "segment_sha256": "f" * 64, "plain": True,
            "status": "FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY",
        })
        manifest_path.write_text(
            json.dumps(preparation, ensure_ascii=False, sort_keys=True), encoding="utf-8",
        )
        with self.assertRaisesRegex(FinalizationError, "formal_delivery_payload_missing"):
            service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(self.store.run(run_id)["status"], "RUNNING")

    # ------------------------------------------------------------------
    # Invalidation: input change invalidates the related verification only
    # ------------------------------------------------------------------

    def test_input_change_invalidates_related_checks_only(self) -> None:
        matter = "matter-h05"
        application = self.application
        for task in ("task-related", "task-unrelated"):
            application.select_business_input({
                "schema_version": "1.0", "matter_id": matter, "business_task_id": task,
                "payload": business_payload(), "established_by": "USER",
                "expected_current_revision": 0, "run_id": None,
            })
        # Both tasks carry a VERIFIED delivery check bound at revision 1,
        # each against its own real run link.
        for task in ("task-related", "task-unrelated"):
            request = baseline_request(
                matter_id=matter, task_id=f"h05-{task}", output_type="fact_inventory",
                objective="H-05 invalidation wiring", matter_profile_ref="cas://" + "a" * 64,
                materials_manifest_ref=None,
            )
            run_id = self.runtime.start(request)["run_id"]
            link = self.store.link_business_run(
                matter, run_id, task, harness_contract_version="jc-harness-local/1",
            )
            self.store.attach_business_run_result(
                link["link_id"], jc_run_ref=f"jc-run-{task}",
                checker_profile="checker-x", result={"business_results": []},
            )
            self.store.record_business_delivery_check(
                matter, run_id, task, jc_run_ref=f"jc-run-{task}",
                artifact_bindings={"conditional_principal.txt": {"sha256": "0" * 64, "length": 1}},
                status="VERIFIED", verification_ref="verified-once",
            )
        # New input CONTENT bytes for task-related only → new snapshot, new
        # selection revision; the old verification for that task goes STALE.
        application.select_business_input({
            "schema_version": "1.0", "matter_id": matter, "business_task_id": "task-related",
            "payload": business_payload(threshold="700"), "established_by": "USER",
            "expected_current_revision": 1, "run_id": None,
        })
        related = self.store.current_business_selection(matter, "task-related")
        unrelated = self.store.current_business_selection(matter, "task-unrelated")
        self.assertEqual(related["revision"], 2)
        self.assertEqual(unrelated["revision"], 1)  # untouched — no re-run
        with closing(self.store._connect()) as connection:
            statuses = dict(connection.execute(
                "SELECT business_task_id,status FROM business_delivery_checks "
                "WHERE matter_id=?",
                (matter,),
            ).fetchall())
        self.assertEqual(statuses["task-related"], "STALE")
        self.assertEqual(statuses["task-unrelated"], "VERIFIED")
        # A late writer still holding revision 1 for task-related is refused
        # (迟到者不盖新版本); re-reading the live revision serializes cleanly.
        with self.assertRaises(MatterConflictError):
            application.select_business_input({
                "schema_version": "1.0", "matter_id": matter,
                "business_task_id": "task-related",
                "payload": business_payload(threshold="600"), "established_by": "USER",
                "expected_current_revision": 1, "run_id": None,
            })
        retried = application.select_business_input({
            "schema_version": "1.0", "matter_id": matter,
            "business_task_id": "task-related",
            "payload": business_payload(threshold="600"), "established_by": "USER",
            "expected_current_revision": 2, "run_id": None,
        })
        self.assertEqual(retried["selection"]["revision"], 3)


if __name__ == "__main__":
    unittest.main()
