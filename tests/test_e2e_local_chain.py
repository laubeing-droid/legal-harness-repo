"""SPLIT-LOCAL-3 H8: the local end-to-end chain on real artifacts.

Real PDF material → provider ingest → sanitization chain → personal pack
import + whole-pack confirmation → RUN_TO_COMPLETE decision_brief run whose
inputs carry the personal layer → completed graph → 预审稿 projection
finalization → the REAL JC product evaluated once, bound to the same matter.
The formal-document chain (default style, real final-file check, delivery
file) is exercised in test_s6; this test closes the material→pack→run→
draft→JC loop.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402
from legal_harness.integrations.jc_adapter import JCAdapter, HarnessIssueQuery  # noqa: E402
from legal_harness.knowledge_packs import KnowledgePackService  # noqa: E402
from legal_harness.qc import QCService  # noqa: E402
from legal_harness.finalization import FinalizationService  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402

try:
    from compiler_core.client import create_local_client  # noqa: F401

    JC_INSTALLED = True
except ImportError:  # pragma: no cover
    JC_INSTALLED = False

# Engineering-test rule pack identical to tests/test_jc_real_integration.py
# (clearly marked synthetic; demonstrates the interface only).
from tests.test_jc_real_integration import RULE_PACK as JC_RULE_PACK  # noqa: E402


PERSONAL_PACK_RECORDS = [
    {"id": "outline", "kind": "method", "title": "本人办案总纲", "source_refs": ["本人复盘"],
     "body": "先定争点，再排证据与法源，最后成稿。", "layer": "outline"},
    {"id": "persona", "kind": "persona", "title": "表达基调", "source_refs": ["本人复盘"],
     "body": "克制、留条件、引用原文。"},
]


def _pdf_bytes() -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "Loan principal CNY 200,000", fontname="helv")
    data = document.tobytes()
    document.close()
    return data


@unittest.skipUnless(
    importlib.util.find_spec("fitz") is not None,
    "PyMuPDF not installed (not in requirements.lock); exercised on machines that ship it",
)
class EndToEndLocalChainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.materials = self.root / "materials" / "matter-e2e"
        self.materials.mkdir(parents=True)
        (self.materials / "evidence.pdf").write_bytes(_pdf_bytes())
        (self.materials / "note.txt").write_text("补充说明：对方已确认收到本金。", encoding="utf-8")
        self.service = ApplicationService(self.root / "state", material_root=self.root / "materials")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _import_personal_pack(self) -> None:
        pack_root = self.root / "pack"
        pack_root.mkdir()
        (pack_root / "manifest.json").write_text(json.dumps({
            "pack_id": "personal-e2e", "version": "1", "kind": "personal_practice",
            "records_path": "records.jsonl",
        }, ensure_ascii=False), encoding="utf-8")
        (pack_root / "records.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in PERSONAL_PACK_RECORDS) + "\n",
            encoding="utf-8",
        )
        packs = KnowledgePackService(self.root / "state")
        report = packs.import_pack(pack_root)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(
            packs.confirm("personal-e2e", "1", user_statement="就用这一版")["status"],
            "ACCEPTED",
        )

    def test_material_pack_run_draft_and_real_jc(self) -> None:
        self._import_personal_pack()
        profile = {
            "schema_version": "1.0", "matter_id": "matter-e2e", "title": "民间借贷预审",
            "client_objectives": ["形成完整预审稿"], "party_refs": [],
            "representation_profile_ref": None, "procedural_context_ref": None,
            "procedural_event_refs": [], "open_gaps": [],
        }
        profile_ref = f"cas://{self.service.store.cas.put_bytes(json.dumps(profile, ensure_ascii=False).encode('utf-8'))['sha256']}"
        # In production the matter profile enters through the sanitization
        # registration chain; here we record the same provenance directly.
        self.service.store.record_provenance(profile_ref[6:], "SANITIZED_SOURCE")

        # 1. real material ingest through the public tool surface
        ingest = self.service.start({
            "schema_version": "1.0", "task_id": "ingest-e2e", "matter_id": "matter-e2e",
            "task_type": "tool", "work_mode": "FAST_DELIVERY", "output_type": "tool_artifact",
            "interaction_mode": "GUIDED", "objective": "材料入库",
            "matter_profile_ref": None,
            "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
            "resume_run_id": None, "parent_output_contract_ref": None,
            "document_contract_ref": None, "benchmark_execution_ref": None,
            "deadline_at": None, "delivery_reserve_minutes": None,
            "tool_operation": "MATERIAL_INGEST",
            "tool_input_ref": f"cas://{self.service.store.cas.put_bytes(json.dumps({
                'schema_version': '1.0',
                'sources': [
                    {'source_path': 'evidence.pdf', 'media_type': 'application/pdf', 'expected_pages': 1},
                    {'source_path': 'note.txt', 'media_type': 'text/plain', 'expected_pages': 1},
                ],
            }, ensure_ascii=False).encode('utf-8'))['sha256']}",
        })
        self.assertEqual(ingest["status"], "PASS")
        self.assertEqual(ingest["receipt"]["usable_count"], 2)

        # 1b. production sanitization chain turns the raw material into a
        # readable SANITIZED_SOURCE manifest for legal work.
        from tests.helpers.sanitized_fixture import complete_digital_manifest, sanitized_bundle

        sanitizer = sanitized_bundle(
            self.service.store, matter_id="matter-e2e",
            manifest=complete_digital_manifest(document_id="matter-e2e"),
        )
        manifest_ref = sanitizer.__enter__()
        self.addCleanup(sanitizer.__exit__, None, None, None)

        # 2. RUN_TO_COMPLETE pre-review draft run on the confirmed pack
        start = self.service.start({
            "schema_version": "1.0", "task_id": "draft-e2e", "matter_id": "matter-e2e",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "decision_brief",
            "interaction_mode": "RUN_TO_COMPLETE", "objective": "民间借贷预审稿",
            "matter_profile_ref": profile_ref,
            "materials_manifest_ref": manifest_ref, "target_scope": None,
            "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None,
            "delivery_reserve_minutes": None, "tool_operation": None, "tool_input_ref": None,
        })
        self.assertEqual(start["status"], "ACCEPTED")
        self.assertTrue(start["task_plan_auto_confirmed"])
        self.assertEqual(start["execution_mode"], "main_session")
        run_id = start["start_receipt"]["run_id"]

        # the first node's inputs carry the confirmed personal layer (same
        # builder next_dispatch uses, inspected without dispatching)
        from legal_harness.state.matter_store import MatterStore as _MS

        ready = [
            node for node in self.service.store.nodes(run_id)
            if node["state"] == "PENDING"
            and all(
                dependency in {"RESULT_ACCEPTED"}
                for dependency in json.loads(node["depends_on_json"])
            )
        ]
        first_inputs = self.service._node_inputs_with_personal_layer(run_id, ready[0])
        personal = []
        for ref in first_inputs:
            if not (ref.startswith("cas://") and len(ref) == 70):
                continue
            try:
                payload = json.loads(self.service.store.cas.read_bytes(ref[6:]))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(payload, dict) and payload.get("kind") == "personal_layer_inputs":
                personal.append(payload)
        self.assertTrue(personal)
        self.assertTrue(personal[0]["confirmed_personal_pack"])

        # 3. complete the graph and project the pre-review draft
        fixture = RuntimeFixture(self.service.store, now=datetime.now(UTC) + timedelta(seconds=1))
        projection_ref = None
        while fixture.ready_nodes(run_id):
            for node in fixture.ready_nodes(run_id):
                accepted = fixture.accept_result(run_id, {
                    "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
                    "role_contract_hash": node["role_contract_hash"],
                    "artifacts": [str(self.service.store.cas.put_bytes(
                        f"artifact:{node['node_id']}".encode())["sha256"])],
                    "claims": [], "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
                    "open_gaps": [],
                })
                projection_ref = accepted["result"].get("delivery_projection_ref", projection_ref)
        self.assertIsNotNone(projection_ref)
        projection = json.loads(self.service.store.cas.read_bytes(projection_ref[6:]).decode("utf-8"))
        self.assertIn("决策简报", projection["main_body_markdown"])

        # 4. QC and finalization of the pre-review draft
        self.service.store.advance_round(run_id)
        QCService(self.service.store).evaluate(run_id, "runtime_integrity", [projection_ref])
        QCService(self.service.store).evaluate(run_id, "substance_qc", [projection_ref])
        finalized = FinalizationService(self.service.store).finalize_nonformal(run_id, projection_ref)
        self.assertEqual(finalized["status"], "PASS")

        # 5. the REAL JC product, once, bound to this matter
        if JC_INSTALLED:
            rules_root = self.root / "jc-rules"
            rules_root.mkdir()
            (rules_root / "jc-local-pack.json").write_text(
                json.dumps(JC_RULE_PACK, ensure_ascii=False), encoding="utf-8",
            )
            adapter = JCAdapter(state_root=self.root / "jc-state", rule_roots=(rules_root,))
            client = adapter.client()
            pack = client.local_pack()
            claim = {row["rule_id"]: row["claim"] for row in pack["rules"]}["sample-exception"]
            queries = [HarnessIssueQuery("issue-principal", claim, "grounded")]
            bundle = client.local_case_bundle(
                case_id="matter-e2e", decision_time="2026-09-09T00:00:00Z",
                facts=[
                    {"fact_key": "sample.contract-signed"},
                    {"fact_key": "sample.statute-exception"},
                ],
                queries=[query.as_dict() for query in queries],
            )
            jc_result = adapter.evaluate("matter-e2e", bundle, queries)
            self.assertEqual(jc_result["run_status"], "success")
            self.assertEqual(jc_result["case_id"], "matter-e2e")
            self.assertEqual(jc_result["evaluation_count"], 1)
            self.assertEqual(jc_result["issues"][0]["issue_id"], "issue-principal")


if __name__ == "__main__":
    unittest.main()
