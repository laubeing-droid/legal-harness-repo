from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.finalization import FinalizationError, FinalizationService  # noqa: E402
from harness.application_service import ApplicationService  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from harness.manuals import ManualService  # noqa: E402
from harness.public_entry import main as public_main  # noqa: E402
from harness.qc import DefectRegistry, QCService  # noqa: E402
from tests.helpers.runtime_fixture import (  # noqa: E402
    FINALIZATION_ASSET_KEY,
    RuntimeFixture,
    VISUAL_KEY,
)


DOCUMENT_TYPES = (
    "complaint", "defense", "appeal", "retrial_application", "agency_statement",
    "legal_opinion", "lawyer_letter", "cross_examination_opinion", "evidence_index", "hearing_outline",
)


def request(matter_id: str, output_type: str) -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": f"task-{output_type}", "matter_id": matter_id,
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": output_type,
        "interaction_mode": "GUIDED", "objective": "S6 test", "matter_profile_ref": "cas://profile",
        "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
        "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": "cas://document" if output_type == "formal_document" else None,
        "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def node_result(
    node: dict[str, object], artifact: str,
    defects: list[dict[str, object]] | None = None,
    open_gaps: list[str] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
        "role_contract_hash": node["role_contract_hash"], "artifacts": [artifact.removeprefix("cas://")], "claims": [],
        "payload": {"issues": [], "defects": defects or [], "proposed_tasks": [], "notes": []},
        "open_gaps": open_gaps or [],
    }


def complete_graph(
    runtime: RuntimeFixture,
    run_id: str,
    artifact: str,
    first_defects: list[dict[str, object]] | None = None,
    first_open_gaps: list[str] | None = None,
) -> None:
    runtime.complete_graph(
        run_id,
        lambda node, first: node_result(
            node, artifact, first_defects if first else None,
            first_open_gaps if first else None,
        ),
    )
    runtime.store.advance_round(run_id)


def build_templates(root: Path) -> None:
    document = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>固定</w:t></w:r></w:p><w:sdt><w:sdtPr><w:alias w:val="正文"/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>待填正文</w:t></w:r></w:p></w:sdtContent></w:sdt><w:sectPr/></w:body></w:document>'
    lines = ['schema_version: "1.0"', "document_types:"]
    for document_type in DOCUMENT_TYPES:
        path = root / f"{document_type}.docx"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", document)
            archive.writestr("word/styles.xml", '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:styleId="Normal"/></w:styles>')
            archive.writestr("word/numbering.xml", '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>')
            archive.writestr("word/header1.xml", "<header>fixed</header>")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.extend((
            f"  {document_type}:",
            f"    template_id: {document_type}-v1",
            f"    template_file: {document_type}.docx",
            f'    template_sha256: "{digest}"',
            "    slots:",
            "      - slot_name: 正文",
            "        content_kind: paragraphs",
        ))
    map_path = root / "template-map.yaml"
    map_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    expression_corpora: dict[str, dict[str, str]] = {}
    for group in ("litigation_document", "legal_analysis", "evidence_trial", "lawyer_letter"):
        corpus_path = root / "expressions" / f"{group}.md"
        corpus_path.parent.mkdir(exist_ok=True)
        corpus_path.write_text(f"# {group}\n\n用户确认的表达证据。\n", encoding="utf-8")
        expression_corpora[group] = {
            "file": corpus_path.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(corpus_path.read_bytes()).hexdigest(),
        }
    manual_receipt = {
        "schema_version": "1.0", "routing_hash": "1" * 64, "index_hash": "2" * 64,
        "document_hashes": ["3" * 64], "document_count": 1, "status": "PASS",
    }
    manual_path = root / "manual-index-receipt.json"
    manual_path.write_text(
        json.dumps(manual_receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    unsigned: dict[str, object] = {
        "schema_version": "1.0", "receipt_id": "fixture-finalization-assets",
        "template_map_sha256": hashlib.sha256(map_path.read_bytes()).hexdigest(),
        "expression_corpora": expression_corpora,
        "manual_index_receipt": {
            "file": manual_path.name, "sha256": hashlib.sha256(manual_path.read_bytes()).hexdigest(),
        },
        "user_message_hash": hashlib.sha256(b"fixture user authorized finalization assets").hexdigest(),
        "authorized_at": datetime.now(UTC).isoformat(),
    }
    receipt = unsigned | {
        "receipt_hmac": hmac.new(
            FINALIZATION_ASSET_KEY,
            json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(),
            hashlib.sha256,
        ).hexdigest(),
    }
    (root / "finalization-assets-receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, sort_keys=True), encoding="utf-8",
    )


class S6QCTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.previous_template_root = os.environ.pop("LH_WORD_TEMPLATE_ROOT", None)

    def tearDown(self) -> None:
        os.environ.pop("LH_WORD_TEMPLATE_ROOT", None)
        if self.previous_template_root is not None:
            os.environ["LH_WORD_TEMPLATE_ROOT"] = self.previous_template_root
        self.temp.cleanup()

    def make_run(
        self,
        output_type: str,
        matter_id: str = "matter-1",
        *,
        request_changes: dict[str, object] | None = None,
        add_rule_issue: bool = False,
    ) -> tuple[MatterStore, RuntimeFixture, str, str]:
        store = MatterStore(self.root / matter_id)
        store.create_matter(matter_id, "cas://profile")
        if add_rule_issue:
            store.add_issue(matter_id, {
                "issue_id": "rule-issue", "question": "待核法律规则", "impact_axis": "RULE",
                "status": "OPEN", "source_refs": ["cas://profile"], "resolution_ref": None,
            })
        runtime = RuntimeFixture(store)
        run_request = request(matter_id, output_type)
        run_request.update(request_changes or {})
        if output_type == "formal_document":
            run_request["document_contract_ref"] = runtime.document_contract_ref()
        run = runtime.start(run_request)
        content = (
            json.dumps({
                "正文": {"kind": "paragraphs", "items": ["事实与理由"], "style_id": "Normal"},
            }, ensure_ascii=False).encode("utf-8")
            if output_type == "formal_document" else b"accepted source"
        )
        artifact = f"cas://{store.cas.put_bytes(content)['sha256']}"
        return store, runtime, run["run_id"], artifact

    def test_defect_open_repair_fix_history_and_hard_gap_rule(self) -> None:
        store, runtime, run_id, artifact = self.make_run("fact_inventory")
        defect = {
            "schema_version": "1.0", "defect_id": "defect-1", "defect_type": "artifact_integrity",
            "severity": "REPAIR", "plane": "runtime_integrity", "target_ref": artifact,
            "evidence_refs": [artifact], "owner_capability": "MATERIAL_COVERAGE", "status": "OPEN",
            "detected_by": "host_tool", "fix_artifact_ref": None,
        }
        source_node = runtime.one_ready_node(run_id)
        runtime.accept_result(run_id, node_result(source_node, artifact, [defect]))
        fixed = f"cas://{store.cas.put_bytes(b'fixed source')['sha256']}"
        runtime.complete_graph(run_id, lambda node, _: node_result(node, fixed))
        store.advance_round(run_id)
        registry, qc = DefectRegistry(store), QCService(store)
        self.assertEqual(qc.evaluate(run_id, "runtime_integrity", [fixed])["status"], "CLOSED_BLOCK")
        with self.assertRaisesRegex(ValueError, "accepted_gap"):
            registry.accept_gap("matter-1", run_id, "defect-1", decision_ref="decision://user")
        with self.assertRaisesRegex(ValueError, "owner"):
            registry.begin_repair("matter-1", "defect-1", owner_capability="DRAFTING")
        registry.begin_repair("matter-1", "defect-1", owner_capability="MATERIAL_COVERAGE")
        with self.assertRaisesRegex(ValueError, "fix_proof"):
            registry.fix("matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE", fix_artifact_ref=artifact, evidence_refs=[])
        with self.assertRaisesRegex(ValueError, "fix_proof"):
            registry.fix(
                "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=fixed, evidence_refs=[artifact],
            )
        with self.assertRaisesRegex(ValueError, "fix_proof"):
            registry.fix(
                "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=fixed, evidence_refs=[fixed, fixed],
            )
        with self.assertRaisesRegex(ValueError, "fix_proof"):
            registry.fix(
                "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=fixed, evidence_refs=[fixed, "https://unsealed.example/evidence"],
            )
        with self.assertRaisesRegex(FileNotFoundError, "cas_artifact_missing"):
            registry.fix(
                "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=fixed, evidence_refs=[fixed, "cas://" + "0" * 64],
            )
        unlinked = f"cas://{store.cas.put_bytes(b'pre-existing but unlinked')['sha256']}"
        with self.assertRaisesRegex(ValueError, "causal_run_output"):
            registry.fix(
                "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=unlinked, evidence_refs=[unlinked],
            )
        parallel_request = request("matter-1", "fact_inventory")
        parallel_request["task_id"] = "parallel-fix-run"
        parallel = runtime.start(parallel_request)
        runtime.complete_graph(
            parallel["run_id"],
            lambda node, _: node_result(node, fixed, open_gaps=[f"parallel:{node['node_id']}"]),
        )
        store.advance_round(parallel["run_id"])
        with self.assertRaisesRegex(ValueError, "defect_run_lineage_invalid"):
            registry.fix(
                "matter-1", parallel["run_id"], "defect-1",
                owner_capability="MATERIAL_COVERAGE",
                fix_artifact_ref=fixed, evidence_refs=[fixed],
            )
        registry.fix(
            "matter-1", run_id, "defect-1", owner_capability="MATERIAL_COVERAGE",
            fix_artifact_ref=fixed, evidence_refs=[fixed],
        )
        self.assertEqual(qc.evaluate(run_id, "runtime_integrity", [fixed])["status"], "PASS")
        qc.evaluate(run_id, "substance_qc", [fixed])
        result = FinalizationService(store).finalize_nonformal(run_id, fixed)
        self.assertTrue(result["committed"])
        with closing(store._connect()) as connection:  # white-box: immutable transition evidence
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM defect_history WHERE defect_id='defect-1'").fetchone()[0], 3)

    def test_qc_rejects_run_linked_supporting_artifact_instead_of_typed_plane_output(self) -> None:
        store, runtime, run_id, artifact = self.make_run("fact_inventory", "matter-qc-output")
        supporting = f"cas://{store.cas.put_bytes(b'supporting-only')['sha256']}"
        root = runtime.one_ready_node(run_id)
        root_result = node_result(root, artifact)
        root_result["artifacts"] = [supporting[6:]]
        root_result["outputs"] = [{
            "output_kind": json.loads(root["required_outputs_json"])[0],
            "artifact_sha256": artifact[6:],
        }]
        runtime.accept_result(run_id, root_result)
        runtime.complete_graph(run_id, lambda node, _: node_result(node, artifact))
        store.advance_round(run_id)
        receipt = QCService(store).evaluate(run_id, "substance_qc", [supporting])
        self.assertEqual(receipt["status"], "CLOSED_BLOCK")
        self.assertIn(
            "substance_qc:authoritative_artifact_set_mismatch",
            receipt["blocking_defect_ids"],
        )

    def test_qc_pass_is_signed_state_bound_and_terminal_denominator_is_store_owned(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "fact_inventory", "matter-qc-authority",
        )
        complete_graph(runtime, run_id, artifact)
        assessment = store.evaluate_qc_state(run_id, "runtime_integrity", [artifact])
        forged = {
            "schema_version": "1.0", "receipt_id": "qc-forged-pass",
            "matter_id": "matter-qc-authority", "run_id": run_id,
            "plane": "runtime_integrity", "output_type": "fact_inventory",
            "graph_hash": store.run(run_id)["graph_hash"], "status": assessment["status"],
            "blocking_defect_ids": assessment["blocking_defect_ids"],
            "checked_defect_ids": assessment["checked_defect_ids"],
            "artifact_refs": [artifact], "qc_basis_hash": assessment["qc_basis_hash"],
            "receipt_hmac": "0" * 64, "checked_at": datetime.now(UTC).isoformat(),
        }
        with self.assertRaisesRegex(ValueError, "qc_receipt_hmac_invalid"):
            store.record_qc_receipt(forged)

        qc = QCService(store)
        qc.evaluate(run_id, "runtime_integrity", [artifact])
        qc.evaluate(run_id, "substance_qc", [artifact])
        terminal = {
            "schema_version": "1.0", "run_id": run_id, "release_status": "DRAFT_READY",
            "output_artifact_refs": [artifact], "open_gaps": [],
            "terminal_at": datetime.now(UTC).isoformat(),
        }
        with self.assertRaisesRegex(TypeError, "required_planes"):
            store.finalize_run_atomic(terminal, required_planes=[])  # type: ignore[call-arg]
        stale_terminal = terminal | {
            "terminal_at": (datetime.now(UTC) - timedelta(minutes=10)).isoformat(),
        }
        with self.assertRaisesRegex(ValueError, "terminal_at_invalid"):
            store.finalize_run_atomic(stale_terminal)

        source_node = store.nodes(run_id)[0]
        blocking_defect = {
            "schema_version": "1.0", "defect_id": "late-blocker", "defect_type": "late_state_change",
            "severity": "BLOCKER", "plane": "runtime_integrity", "target_ref": artifact,
            "evidence_refs": [artifact], "owner_capability": str(source_node["capability"]),
            "status": "OPEN", "detected_by": "host_tool", "fix_artifact_ref": None,
        }
        with store.transaction() as connection:
            store._apply_defect(  # white-box: simulate an authoritative blocker arriving after PASS
                connection, "matter-qc-authority", run_id, str(source_node["node_id"]), blocking_defect,
            )
        with self.assertRaisesRegex(ValueError, "terminal_qc_invalid:runtime_integrity"):
            FinalizationService(store).finalize_nonformal(run_id, artifact)

    def test_store_rejects_simplified_formal_document_receipt(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-formal-store-boundary",
        )
        complete_graph(runtime, run_id, artifact)
        qc = QCService(store)
        qc_refs = [
            f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]
        terminal = {
            "schema_version": "1.0", "run_id": run_id, "release_status": "DRAFT_READY",
            "output_artifact_refs": [artifact], "open_gaps": [],
            "terminal_at": datetime.now(UTC).isoformat(),
        }
        simplified_receipt = {
            "run_id": run_id, "output_sha256": artifact[6:], "qc_receipt_refs": qc_refs,
            "document_contract_ref": store.run(run_id)["document_contract_ref"],
            "document_contract_hash": str(store.run(run_id)["document_contract_ref"])[6:],
        }
        with self.assertRaisesRegex(ValueError, "document_receipt_fields_invalid"):
            store.finalize_run_atomic(terminal, document_receipt=simplified_receipt)
        self.assertEqual(store.run(run_id)["status"], "RUNNING")

    def test_note_gap_requires_user_decision_and_yields_reservation(self) -> None:
        store, runtime, run_id, artifact = self.make_run("legal_research", "matter-note")
        defect = {
            "schema_version": "1.0", "defect_id": "note-1", "defect_type": "non_decisive_style",
            "severity": "NOTE", "plane": "substance_qc", "target_ref": artifact,
            "evidence_refs": [artifact], "owner_capability": "LEGAL_RESEARCH", "status": "OPEN",
            "detected_by": "adversarial-review-agent", "fix_artifact_ref": None,
        }
        complete_graph(runtime, run_id, artifact, [defect])
        with self.assertRaisesRegex(ValueError, "decision"):
            DefectRegistry(store).accept_gap("matter-note", run_id, "note-1", decision_ref="plain-json")
        receipt = runtime.human_decision_receipt("matter-note", run_id, "note-1")
        application = ApplicationService(store.state_root)
        recorded = application.record_human_decision(receipt)
        self.assertEqual(recorded["status"], "ACCEPTED")
        accepted = application.accept_defect_gap({
            "schema_version": "1.0", "matter_id": "matter-note", "run_id": run_id,
            "defect_id": "note-1", "decision_ref": recorded["decision_ref"],
        })
        self.assertEqual(accepted["defect"]["status"], "ACCEPTED_GAP")
        with closing(store._connect()) as connection:
            state = connection.execute(
                "SELECT state FROM human_decision_receipts WHERE receipt_id=?",
                (receipt["receipt_id"],),
            ).fetchone()[0]
        self.assertEqual(state, "CONSUMED")
        qc = QCService(store)
        qc.evaluate(run_id, "runtime_integrity", [artifact])
        qc.evaluate(run_id, "substance_qc", [artifact])
        result = FinalizationService(store).finalize_nonformal(run_id, artifact, open_gaps=["note-1"])
        self.assertEqual(result["terminal_result"]["release_status"], "DRAFT_READY_WITH_RESERVATIONS")
        self.assertIn("accepted_gap_defect:note-1", result["terminal_result"]["open_gaps"])

    def test_human_decision_receipt_is_sealed_bounded_atomic_and_single_use(self) -> None:
        store, runtime, run_id, artifact = self.make_run("legal_research", "matter-decision")
        defects = [
            {
                "schema_version": "1.0", "defect_id": defect_id, "defect_type": "non_decisive_style",
                "severity": "NOTE", "plane": "substance_qc", "target_ref": artifact,
                "evidence_refs": [artifact], "owner_capability": "LEGAL_RESEARCH", "status": "OPEN",
                "detected_by": "adversarial-review-agent", "fix_artifact_ref": None,
            }
            for defect_id in ("note-a", "note-b", "note-c")
        ]
        complete_graph(runtime, run_id, artifact, defects)
        parallel_request = request("matter-decision", "legal_research")
        parallel_request["task_id"] = "parallel-decision-run"
        parallel = runtime.start(parallel_request)
        with self.assertRaisesRegex(ValueError, "defect_run_lineage_invalid"):
            store.record_human_decision(runtime.human_decision_receipt(
                "matter-decision", parallel["run_id"], "note-a",
            ))

        recovery_request = request("matter-decision", "legal_research")
        recovery_request.update({
            "task_id": "recovery-decision-run", "work_mode": "RECOVER_RUN",
            "resume_run_id": run_id,
            "parent_output_contract_ref": runtime.output_contract_ref("legal_research", None),
        })
        recovery = runtime.start(recovery_request)
        recovery_receipt = runtime.human_decision_receipt(
            "matter-decision", recovery["run_id"], "note-c",
        )
        recovery_recorded = store.record_human_decision(recovery_receipt)
        DefectRegistry(store).accept_gap(
            "matter-decision", recovery["run_id"], "note-c",
            decision_ref=recovery_recorded["decision_ref"],
        )
        source_note = next(
            defect for defect in store.defects_for_run(run_id)
            if defect["defect_id"] == "note-c"
        )
        recovery_note = next(
            defect for defect in store.defects_for_run(recovery["run_id"])
            if defect["defect_id"] == "note-c"
        )
        self.assertEqual(source_note["status"], "IN_REPAIR")
        self.assertEqual(recovery_note["status"], "ACCEPTED_GAP")
        self.assertNotIn(
            "accepted_gap_defect:note-c",
            store.authoritative_run_open_gaps(run_id),
        )
        self.assertIn(
            "accepted_gap_defect:note-c",
            store.authoritative_run_open_gaps(recovery["run_id"]),
        )
        receipt = runtime.human_decision_receipt("matter-decision", run_id, "note-a")
        tampered = dict(receipt)
        tampered["user_message_hash"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "signature_invalid"):
            store.record_human_decision(tampered)
        expired_at = datetime.now(UTC) - timedelta(minutes=20)
        expired = runtime.human_decision_receipt(
            "matter-decision", run_id, "note-a", issued_at=expired_at,
            expires_at=expired_at + timedelta(minutes=10),
        )
        with self.assertRaisesRegex(ValueError, "outside_validity"):
            store.record_human_decision(expired)

        recorded = store.record_human_decision(receipt)
        replayed = store.record_human_decision(receipt)
        self.assertTrue(replayed["replayed"])
        same_nonce = runtime.human_decision_receipt(
            "matter-decision", run_id, "note-b", nonce=receipt["nonce"],
        )
        with self.assertRaisesRegex(ValueError, "replay_conflict"):
            store.record_human_decision(same_nonce)
        registry = DefectRegistry(store)
        with self.assertRaisesRegex(ValueError, "binding_mismatch"):
            registry.accept_gap(
                "matter-decision", run_id, "note-b", decision_ref=recorded["decision_ref"],
            )
        with closing(store._connect()) as connection:
            self.assertEqual(connection.execute(
                "SELECT state FROM human_decision_receipts WHERE receipt_id=?",
                (receipt["receipt_id"],),
            ).fetchone()[0], "READY")
        registry.accept_gap(
            "matter-decision", run_id, "note-a", decision_ref=recorded["decision_ref"],
        )
        with self.assertRaisesRegex(ValueError, "already_consumed"):
            registry.accept_gap(
                "matter-decision", run_id, "note-b", decision_ref=recorded["decision_ref"],
            )
        with self.assertRaisesRegex(ValueError, "already_consumed"):
            store.record_human_decision(receipt)

    def test_agent_open_gap_is_authoritative_and_cancelled_node_blocks_terminal(self) -> None:
        store, runtime, run_id, artifact = self.make_run("fact_inventory", "matter-agent-gap")
        complete_graph(runtime, run_id, artifact, first_open_gaps=["source-page-unreadable"])
        qc = QCService(store)
        qc.evaluate(run_id, "runtime_integrity", [artifact])
        qc.evaluate(run_id, "substance_qc", [artifact])
        result = FinalizationService(store).finalize_nonformal(run_id, artifact, open_gaps=[])
        self.assertEqual(result["terminal_result"]["release_status"], "DRAFT_READY_WITH_RESERVATIONS")
        self.assertIn("issue_frame:source-page-unreadable", result["terminal_result"]["open_gaps"])

        blocked_store, blocked_runtime, blocked_run_id, blocked_artifact = self.make_run(
            "fact_inventory", "matter-cancelled",
        )
        complete_graph(blocked_runtime, blocked_run_id, blocked_artifact)
        with blocked_store.transaction() as connection:
            connection.execute(
                "UPDATE graph_nodes SET state='CANCELLED' WHERE run_id=? AND node_type='issue_frame'",
                (blocked_run_id,),
            )
        blocked_qc = QCService(blocked_store)
        blocked_qc.evaluate(blocked_run_id, "runtime_integrity", [blocked_artifact])
        blocked_qc.evaluate(blocked_run_id, "substance_qc", [blocked_artifact])
        with self.assertRaisesRegex(FinalizationError, "terminal_cancelled_node_not_authorized"):
            FinalizationService(blocked_store).finalize_nonformal(blocked_run_id, blocked_artifact)

    def test_deadline_cancelled_research_blocks_formal_delivery(self) -> None:
        deadline = datetime.now(UTC) + timedelta(minutes=5)
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-deadline-reservation",
            request_changes={
                "deadline_at": deadline.isoformat(), "delivery_reserve_minutes": 15,
            },
            add_rule_issue=True,
        )
        while True:
            node = runtime.one_ready_node(run_id)
            if node["capability"] == "LEGAL_RESEARCH":
                break
            runtime.accept_result(run_id, node_result(node, artifact))
        advanced = store.advance_round(run_id, now=datetime.now(UTC))
        self.assertEqual(advanced["phase"], "FINALIZATION")
        self.assertEqual(advanced["status"], "STALLED_RECOVERABLE")
        research_node = next(node for node in store.nodes(run_id) if node["capability"] == "LEGAL_RESEARCH")
        self.assertEqual(research_node["state"], "CANCELLED")
        runtime.complete_graph(run_id, lambda node, _: node_result(node, artifact))
        template_root = self.root / "deadline-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        service = FinalizationService(store)
        with self.assertRaisesRegex(FinalizationError, "run_not_ready_for_finalization"):
            service.prepare_formal(
                run_id, "complaint", "deadline.docx", artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=["prior-client-marker"],
            )
        self.assertFalse((store.state_root / "deliveries" / run_id / "deadline.docx").exists())

    def test_formal_finalization_rejects_graph_without_accepted_research(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-missing-research",
        )
        complete_graph(runtime, run_id, artifact)
        with store.transaction() as connection:
            connection.execute(
                "UPDATE graph_nodes SET capability='MATERIAL_COVERAGE' "
                "WHERE run_id=? AND capability='LEGAL_RESEARCH'",
                (run_id,),
            )
        template_root = self.root / "missing-research-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        with self.assertRaisesRegex(FinalizationError, "formal_legal_research_not_accepted"):
            FinalizationService(store).prepare_formal(
                run_id, "complaint", "missing-research.docx", artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=[],
            )

    def test_formal_finalization_rejects_research_with_open_gap(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-research-gap",
        )
        runtime.complete_graph(
            run_id,
            lambda node, _: node_result(
                node,
                artifact,
                open_gaps=(
                    ["critical-law-source-missing"]
                    if node["capability"] == "LEGAL_RESEARCH"
                    else None
                ),
            ),
        )
        store.advance_round(run_id)
        template_root = self.root / "research-gap-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        with self.assertRaisesRegex(FinalizationError, "formal_legal_research_critical_gap"):
            FinalizationService(store).prepare_formal(
                run_id, "complaint", "research-gap.docx", artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=[],
            )

    def test_formal_finalization_binds_visual_hmac_and_commits_atomically(self) -> None:
        store, runtime, run_id, artifact = self.make_run("formal_document", "matter-formal")
        complete_graph(runtime, run_id, artifact)
        qc = QCService(store)
        refs = []
        for plane in qc.required_planes("formal_document"):
            refs.append(f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}")
        template_root = self.root / "word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)

        def inspector(path: Path) -> dict[str, object]:
            preparation = json.loads((path.parent / "preparation.json").read_text(encoding="utf-8"))
            payload: dict[str, object] = {
                "schema_version": "1.0", "receipt_id": "visual-1", "run_id": run_id,
                "preparation_hmac": preparation["preparation_hmac"],
                "privacy_check_hash": preparation["privacy_check_hash"],
                "document_contract_hash": preparation["document_contract_hash"],
                "status": "PASS",
                "application": "Microsoft Word", "application_version": "16.0-test",
                "output_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "render_sha256": hashlib.sha256(b"rendered-pages").hexdigest(), "page_count": 1,
                "repair_prompt": False, "receipt_hmac": "", "checked_at": datetime.now(UTC).isoformat(),
            }
            payload["receipt_hmac"] = hmac.new(VISUAL_KEY, json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()
            return payload

        target = store.state_root / "deliveries" / run_id / "complaint.docx"
        service = FinalizationService(store)
        self.assertEqual(service.readiness()["status"], "PASS")
        with self.subTest(finalization_assets="externally_hash_bound"):
            key_path = store.state_root / "credentials/visual-receipt-verification.key"
            key_path.unlink()
            with self.assertRaisesRegex(FinalizationError, "verification_key_unavailable"):
                service.finalize_formal(
                    run_id, "complaint", target, artifact,
                    visual_inspector=inspector, qc_receipt_refs=refs,
                    forbidden_values=["prior-client-marker"],
                )
            key_path.write_bytes(VISUAL_KEY)
            unlinked = f"cas://{store.cas.put_bytes(json.dumps({
                '正文': {'kind': 'paragraphs', 'items': ['未审内容'], 'style_id': 'Normal'},
            }, ensure_ascii=False).encode('utf-8'))['sha256']}"
            with self.assertRaisesRegex(FinalizationError, "not_linked_to_run"):
                service.prepare_formal(
                    run_id, "complaint", target.name, unlinked,
                    qc_receipt_refs=refs, forbidden_values=["prior-client-marker"],
                )
            with self.assertRaisesRegex(FinalizationError, "privacy_forbidden_values_required"):
                service.prepare_formal(
                    run_id, "complaint", target.name, artifact,
                    qc_receipt_refs=refs, forbidden_values=[],
                )
            with self.assertRaisesRegex(FinalizationError, "visual_inspector"):
                service.finalize_formal(
                    run_id, "complaint", target, artifact,
                    visual_inspector=None, qc_receipt_refs=refs,
                    forbidden_values=["prior-client-marker"],
                )
            with self.assertRaisesRegex(FinalizationError, "document_type_contract_mismatch"):
                service.prepare_formal(
                    run_id, "defense", target.name, artifact,
                    qc_receipt_refs=refs, forbidden_values=["prior-client-marker"],
                )
            prepared = service.prepare_formal(
                run_id, "complaint", target.name, artifact,
                qc_receipt_refs=refs,
                forbidden_values=["prior-client-marker"],
            )
            preparation = json.loads(
                (Path(prepared["staging_path"]).parent / "preparation.json").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                preparation["readiness_evidence_hash"], service.readiness()["readiness_evidence_hash"],
            )
            visual = inspector(Path(prepared["staging_path"]))
            tampered_visual = dict(visual)
            tampered_visual["document_contract_hash"] = "0" * 64
            tampered_visual["receipt_hmac"] = ""
            tampered_visual["receipt_hmac"] = hmac.new(
                VISUAL_KEY,
                json.dumps(tampered_visual, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(),
                hashlib.sha256,
            ).hexdigest()
            with self.assertRaisesRegex(FinalizationError, "visual_output_binding_invalid"):
                service.commit_formal(run_id, tampered_visual)
            template_path = template_root / "complaint.docx"
            template_bytes = template_path.read_bytes()
            template_path.write_bytes(template_bytes + b"drift")
            with self.assertRaisesRegex(FinalizationError, "template_hash_drift"):
                service.commit_formal(run_id, visual)
            template_path.write_bytes(template_bytes)
            corpus_path = template_root / "expressions/legal_analysis.md"
            corpus_bytes = corpus_path.read_bytes()
            corpus_path.write_bytes(corpus_bytes + b"drift")
            with self.assertRaisesRegex(FinalizationError, "expression_corpus_hash_drift"):
                service.commit_formal(run_id, visual)
            corpus_path.write_bytes(corpus_bytes)
            manual_receipt_path = template_root / "manual-index-receipt.json"
            manual_receipt_bytes = manual_receipt_path.read_bytes()
            manual_receipt_path.unlink()
            with self.assertRaisesRegex(FinalizationError, "manual_index_receipt_missing"):
                service.commit_formal(run_id, visual)
            manual_receipt_path.write_bytes(manual_receipt_bytes)
            assets_receipt_path = template_root / "finalization-assets-receipt.json"
            assets_receipt_bytes = assets_receipt_path.read_bytes()
            assets_receipt_path.unlink()
            with self.assertRaisesRegex(FinalizationError, "finalization_assets_receipt_missing"):
                service.commit_formal(run_id, visual)
            assets_receipt_path.write_bytes(assets_receipt_bytes)
            changed_assets = json.loads(assets_receipt_bytes.decode("utf-8"))
            changed_assets["receipt_id"] = "fixture-finalization-assets-changed"
            changed_unsigned = {
                name: value for name, value in changed_assets.items() if name != "receipt_hmac"
            }
            changed_assets["receipt_hmac"] = hmac.new(
                FINALIZATION_ASSET_KEY,
                json.dumps(changed_unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(),
                hashlib.sha256,
            ).hexdigest()
            assets_receipt_path.write_text(
                json.dumps(changed_assets, ensure_ascii=False, sort_keys=True), encoding="utf-8",
            )
            self.assertEqual(service.readiness()["status"], "PASS")
            with self.assertRaisesRegex(FinalizationError, "readiness_evidence_changed"):
                service.commit_formal(run_id, visual)
            assets_receipt_path.write_bytes(assets_receipt_bytes)

            original_finalize = store.finalize_run_atomic

            def reject_extra_output_then_commit(
                terminal: dict[str, object], *, document_receipt: dict[str, object] | None = None,
            ) -> dict[str, object]:
                forged_receipt = dict(document_receipt or {})
                forged_receipt["receipt_hmac"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "document_receipt_hmac_invalid"):
                    original_finalize(terminal, document_receipt=forged_receipt)
                extra_ref = f"cas://{store.cas.put_bytes(b'extra formal output')['sha256']}"
                with self.assertRaisesRegex(ValueError, "formal_output_not_exact"):
                    original_finalize(
                        terminal | {"output_artifact_refs": [*terminal["output_artifact_refs"], extra_ref]},
                        document_receipt=document_receipt,
                    )
                return original_finalize(terminal, document_receipt=document_receipt)

            with patch.object(store, "finalize_run_atomic", side_effect=reject_extra_output_then_commit):
                result = service.commit_formal(run_id, visual)
        self.assertTrue(target.is_file())
        self.assertEqual(result["document_receipt"]["output_sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(result["document_receipt"]["privacy_checked_value_count"], 1)
        self.assertEqual(store.run(run_id)["status"], "TERMINAL")

    def test_formal_commit_recovers_only_signed_promotion_after_process_crash(self) -> None:
        store, runtime, run_id, artifact = self.make_run("formal_document", "matter-crash-recovery")
        complete_graph(runtime, run_id, artifact)
        qc = QCService(store)
        refs = [
            f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]
        template_root = self.root / "crash-recovery-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        service = FinalizationService(store)
        prepared = service.prepare_formal(
            run_id, "complaint", "crash-recovery.docx", artifact,
            qc_receipt_refs=refs, forbidden_values=["prior-client-marker"],
        )
        staging = Path(prepared["staging_path"])
        manifest_path = staging.parent / "preparation.json"
        preparation = json.loads(manifest_path.read_text(encoding="utf-8"))
        target = store.state_root / "deliveries" / run_id / "crash-recovery.docx"
        visual: dict[str, object] = {
            "schema_version": "1.0", "receipt_id": "visual-crash-recovery", "run_id": run_id,
            "preparation_hmac": preparation["preparation_hmac"],
            "privacy_check_hash": preparation["privacy_check_hash"],
            "document_contract_hash": preparation["document_contract_hash"],
            "status": "PASS", "application": "Microsoft Word", "application_version": "16-test",
            "output_sha256": preparation["output_sha256"],
            "render_sha256": hashlib.sha256(b"crash-recovery-render").hexdigest(),
            "page_count": 1, "repair_prompt": False, "receipt_hmac": "",
            "checked_at": datetime.now(UTC).isoformat(),
        }
        visual["receipt_hmac"] = hmac.new(
            VISUAL_KEY,
            json.dumps(visual, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(),
            hashlib.sha256,
        ).hexdigest()

        target.parent.mkdir(parents=True)
        target.write_bytes(staging.read_bytes())
        with self.assertRaisesRegex(FinalizationError, "output_exists_refused"):
            service.commit_formal(run_id, visual)
        intent_path = manifest_path.with_name("promotion-intent.json")
        self.assertFalse(intent_path.exists())
        target.unlink()

        service._write_promotion_intent(
            preparation, visual, staging, manifest_path, target,
        )
        intent_bytes = intent_path.read_bytes()
        competing_visual = dict(visual)
        competing_visual["receipt_id"] = "visual-crash-recovery-competing"
        competing_visual["render_sha256"] = hashlib.sha256(b"competing-render").hexdigest()
        competing_visual["receipt_hmac"] = ""
        competing_visual["receipt_hmac"] = hmac.new(
            VISUAL_KEY,
            json.dumps(
                competing_visual, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode(),
            hashlib.sha256,
        ).hexdigest()
        with patch.object(service, "_path_present", return_value=False):
            with self.assertRaisesRegex(FinalizationError, "promotion_intent_binding_invalid"):
                service._write_promotion_intent(
                    preparation, competing_visual, staging, manifest_path, target,
                )
        self.assertEqual(intent_path.read_bytes(), intent_bytes)
        os.rename(staging, target)
        self.assertFalse(staging.exists())
        self.assertTrue(target.is_file())
        self.assertEqual(store.run(run_id)["status"], "RUNNING")

        tampered_intent = json.loads(intent_bytes)
        tampered_intent["target_path"] = str(target.with_name("other.docx"))
        intent_path.write_text(json.dumps(tampered_intent), encoding="utf-8")
        with self.assertRaisesRegex(FinalizationError, "promotion_intent_hmac_invalid"):
            service.commit_formal(run_id, visual)
        self.assertEqual(store.run(run_id)["status"], "RUNNING")
        intent_path.write_bytes(intent_bytes)

        result = service.commit_formal(run_id, visual)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(store.run(run_id)["status"], "TERMINAL")
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), preparation["output_sha256"])
        self.assertFalse(manifest_path.exists())
        self.assertFalse(intent_path.exists())

    def test_production_readiness_is_honestly_blocked(self) -> None:
        store, _, _, _ = self.make_run("formal_document", "matter-block")
        ready = FinalizationService(store).readiness()
        self.assertEqual(ready["status"], "CLOSED_BLOCK")
        self.assertIn("ten_user_word_templates", ready["reason"])

    def test_formal_output_name_uses_win32_safe_segment_rules(self) -> None:
        store = MatterStore(self.root / "output-name-state")
        RuntimeFixture(store)
        service = FinalizationService(store)
        for invalid in (
            "CON.docx", "nul.docx", "report.docx:secret.docx", "bad?.docx",
            "bad<name>.docx", "trailing.docx ", "UPPER.DOCX", "．hidden.docx",
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(
                FinalizationError, "formal_output_name_invalid",
            ):
                service._output_name(invalid)
        run_id = "casefold-run"
        preparation_root = store.state_root / "finalization" / run_id
        preparation_root.mkdir(parents=True)
        (preparation_root / "Report.docx").write_bytes(b"existing")
        with self.assertRaisesRegex(FinalizationError, "case_collision"):
            service._preparation_paths(run_id, "report.docx")

    def test_finalization_readiness_is_dynamic_hash_bound_and_fail_closed(self) -> None:
        store = MatterStore(self.root / "readiness-state")
        RuntimeFixture(store)
        service = FinalizationService(store)
        self.assertEqual(service.readiness()["status"], "CLOSED_BLOCK")
        template_root = self.root / "readiness-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        ready = service.readiness()
        self.assertEqual(ready["status"], "PASS")
        self.assertEqual(len(ready["template_hashes"]), 10)
        self.assertEqual(len(ready["expression_corpus_hashes"]), 4)
        corpus = template_root / "expressions/legal_analysis.md"
        corpus.write_text("tampered", encoding="utf-8")
        self.assertIn("expression_corpus_hash_drift", service.readiness()["reason"])
        build_templates(template_root)
        receipt_path = template_root / "finalization-assets-receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["user_message_hash"] = "0" * 64
        receipt_path.write_text(json.dumps(receipt, sort_keys=True), encoding="utf-8")
        self.assertIn("receipt_hmac_invalid", service.readiness()["reason"])

    def test_public_entry_reaches_two_step_formal_finalization(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-public-formal",
            request_changes={"interaction_mode": "BENCHMARK"},
        )
        complete_graph(runtime, run_id, artifact)
        qc = QCService(store)
        qc_refs = [
            f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]
        template_root = self.root / "public-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        prepare_command = {
            "schema_version": "1.0", "run_id": run_id, "document_type": "complaint",
            "output_name": "public-complaint.docx",
            "fills_ref": artifact,
            "qc_receipt_refs": qc_refs, "forbidden_values": ["prior-client-marker"],
        }
        prepare_path = self.root / "prepare.json"
        prepare_path.write_text(json.dumps(prepare_command, ensure_ascii=False), encoding="utf-8")
        application = ApplicationService(store.state_root, host_adapter=runtime.adapter)
        manual_repository = self.root / "public-manual-repository"
        (manual_repository / "rules").mkdir(parents=True)
        shutil.copyfile(
            ROOT / "rules/manual-routing.yaml", manual_repository / "rules/manual-routing.yaml",
        )
        manual_path = manual_repository / "manuals/10-民事与商事/具体事项/测试说明书.md"
        manual_path.parent.mkdir(parents=True)
        manual_bytes = "# 测试说明书\n\n## 终局核对\n\n用户确认的测试办案方法。\n".encode("utf-8")
        manual_path.write_bytes(manual_bytes)
        confirmation_ledger = store.state_root / "manuals/confirmation-ledger.jsonl"
        confirmation_ledger.parent.mkdir(parents=True, exist_ok=True)
        confirmation_ledger.write_text(json.dumps({
            "path": "manuals/10-民事与商事/具体事项/测试说明书.md",
            "sha256": hashlib.sha256(manual_bytes).hexdigest(),
            "decision": "USER_CONFIRMED_AUTHORSHIP", "user_message_hash": "a" * 64,
            "confirmed_at": datetime.now(UTC).isoformat(),
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        application.manuals = ManualService(store.state_root, repository_root=manual_repository)
        protected_host_env = {
            "LH_LEGAL_STATE_ROOT": str(store.state_root),
            "LH_HOST_BROKER_VERIFY_KEY": str(
                store.state_root / "credentials/host-broker-verification.key",
            ),
        }
        with (
            patch.dict(os.environ, protected_host_env),
            patch("harness.public_entry.service", return_value=application),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(public_main(["--prepare-formal-json", str(prepare_path)]), 0)
        prepared = json.loads(output.getvalue())
        self.assertEqual(prepared["status"], "NEEDS_VISUAL_INSPECTION", prepared)
        staging = Path(prepared["staging_path"])
        visual: dict[str, object] = {
            "schema_version": "1.0", "receipt_id": "visual-public", "run_id": run_id,
            "preparation_hmac": prepared["preparation_hmac"],
            "privacy_check_hash": prepared["privacy_check_hash"],
            "document_contract_hash": prepared["document_contract_hash"],
            "status": "PASS",
            "application": "WPS Writer", "application_version": "test",
            "output_sha256": hashlib.sha256(staging.read_bytes()).hexdigest(),
            "render_sha256": hashlib.sha256(b"public-render").hexdigest(), "page_count": 1,
            "repair_prompt": False, "receipt_hmac": "", "checked_at": datetime.now(UTC).isoformat(),
        }
        visual["receipt_hmac"] = hmac.new(
            VISUAL_KEY,
            json.dumps(visual, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(),
            hashlib.sha256,
        ).hexdigest()
        commit_path = self.root / "commit.json"
        commit_path.write_text(json.dumps({
            "schema_version": "1.0", "run_id": run_id, "visual_receipt": visual,
        }, ensure_ascii=False), encoding="utf-8")
        with (
            patch.dict(os.environ, protected_host_env),
            patch("harness.public_entry.service", return_value=application),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(public_main(["--commit-formal-json", str(commit_path)]), 0)
        committed = json.loads(output.getvalue())
        self.assertEqual(committed["status"], "PASS")
        self.assertEqual(application.status(run_id)["run"]["status"], "TERMINAL")
        self.assertIsNotNone(application.status(run_id)["terminal_result"])


if __name__ == "__main__":
    unittest.main()
