from __future__ import annotations

import hashlib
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

from docx import Document

from harness.finalization import FinalizationError, FinalizationService  # noqa: E402
from harness.application_service import ApplicationService  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from harness.manuals import ManualService  # noqa: E402
from harness.public_entry import main as public_main  # noqa: E402
from harness.qc import DefectRegistry, QCService  # noqa: E402
from harness.word_template import WordTemplateError  # noqa: E402
from tests.helpers.runtime_fixture import (  # noqa: E402
    RuntimeFixture,
    baseline_request,
)


DOCUMENT_TYPES = (
    "complaint", "defense", "appeal", "retrial_application", "agency_statement",
    "legal_opinion", "lawyer_letter", "cross_examination_opinion", "evidence_index", "hearing_outline",
)
FORBIDDEN = ["prior-client-marker"]


def request(matter_id: str, output_type: str) -> dict[str, object]:
    return baseline_request(
        matter_id=matter_id, task_id=f"task-{output_type}", output_type=output_type,
        objective="S6 test", matter_profile_ref="cas://profile",
        materials_manifest_ref=None,
        document_contract_ref="cas://document" if output_type == "formal_document" else None,
    )


def node_result(
    node: dict[str, object], artifact: str,
    defects: list[dict[str, object]] | None = None,
    open_gaps: list[str, object] | None = None,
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
    first_open_gaps: list[str, object] | None = None,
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
    """User template root: minimal-but-valid DOCX per type plus template-map.yaml."""
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    document = f'<w:document {ns}><w:body><w:p><w:r><w:t>固定</w:t></w:r></w:p><w:sdt><w:sdtPr><w:alias w:val="正文"/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>待填正文</w:t></w:r></w:p></w:sdtContent></w:sdt><w:sectPr/></w:body></w:document>'
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
        '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
        '</Relationships>'
    )
    lines = ['schema_version: "1.0"', "document_types:"]
    for document_type in DOCUMENT_TYPES:
        path = root / f"{document_type}.docx"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", content_types)
            archive.writestr("_rels/.rels", root_rels)
            archive.writestr("word/_rels/document.xml.rels", document_rels)
            archive.writestr("word/document.xml", document)
            archive.writestr("word/styles.xml", f'<w:styles {ns}><w:style w:type="paragraph" w:styleId="Normal"/></w:styles>')
            archive.writestr("word/numbering.xml", f'<w:numbering {ns}/>')
            archive.writestr("word/header1.xml", f'<w:hdr {ns}><w:p><w:r><w:t>固定页眉</w:t></w:r></w:p></w:hdr>')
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
    (root / "template-map.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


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
        fills_items: list[str] | None = None,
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
        items = fills_items if fills_items is not None else ["事实与理由"]
        content = (
            json.dumps({
                "正文": {"kind": "paragraphs", "items": items, "style_id": "Normal"},
            }, ensure_ascii=False).encode("utf-8")
            if output_type == "formal_document" else b"accepted source"
        )
        artifact = f"cas://{store.cas.put_bytes(content)['sha256']}"
        return store, runtime, run["run_id"], artifact

    def qc_refs(self, store: MatterStore, run_id: str, artifact: str) -> list[str]:
        qc = QCService(store)
        return [
            f"qc://{qc.evaluate(run_id, plane, [artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]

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

    def test_qc_pass_is_state_bound_and_terminal_denominator_is_store_owned(self) -> None:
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
            "receipt_sha256": "0" * 64, "checked_at": datetime.now(UTC).isoformat(),
        }
        with self.assertRaisesRegex(ValueError, "qc_receipt_digest_invalid"):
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
        # SPLIT-LOCAL-3: only future terminal times are rejected; a completed
        # moment in the past is a legitimate terminal time (no 5-minute cap).
        future_terminal = terminal | {
            "terminal_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        }
        with self.assertRaisesRegex(ValueError, "terminal_at_invalid"):
            store.finalize_run_atomic(future_terminal)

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
        qc_refs = self.qc_refs(store, run_id, artifact)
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
        with self.assertRaisesRegex(ValueError, "terminal_document_receipt_fields_invalid"):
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

    def test_human_decision_receipt_is_bounded_atomic_and_single_use(self) -> None:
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
        recorded = store.record_human_decision(receipt)
        # SPLIT-LOCAL-3: receipts carry no host signature; replay protection is
        # by receipt hash and nonce — a same-nonce mutated copy is a conflict.
        tampered = dict(receipt)
        tampered["user_message_hash"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "replay_conflict"):
            store.record_human_decision(tampered)
        expired_at = datetime.now(UTC) - timedelta(minutes=20)
        expired = runtime.human_decision_receipt(
            "matter-decision", run_id, "note-a", issued_at=expired_at,
            expires_at=expired_at + timedelta(minutes=10),
        )
        with self.assertRaisesRegex(ValueError, "outside_validity"):
            store.record_human_decision(expired)
        # No 15-minute TTL cap: a user-issued two-hour window is legitimate.
        long_window = runtime.human_decision_receipt(
            "matter-decision", run_id, "note-b",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        self.assertEqual(store.record_human_decision(long_window)["status"], "ACCEPTED")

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
        with self.assertRaisesRegex(ValueError, "defect_transition_forbidden"):
            registry.accept_gap(
                "matter-decision", run_id, "note-a", decision_ref=recorded["decision_ref"],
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
        service = FinalizationService(store)
        with self.assertRaisesRegex(FinalizationError, "run_not_ready_for_finalization"):
            service.prepare_formal(
                run_id, "complaint", "deadline.docx", artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=FORBIDDEN,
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
        with self.assertRaisesRegex(FinalizationError, "formal_legal_research_critical_gap"):
            FinalizationService(store).prepare_formal(
                run_id, "complaint", "research-gap.docx", artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=[],
            )

    def test_formal_default_style_prepare_and_commit_with_real_file_check(self) -> None:
        """New core flow: no user template → honest default style; commit runs
        the real final-file check on the exact delivered file."""
        store, runtime, run_id, artifact = self.make_run("formal_document", "matter-formal")
        complete_graph(runtime, run_id, artifact)
        refs = self.qc_refs(store, run_id, artifact)
        target = store.state_root / "deliveries" / run_id / "complaint.docx"
        service = FinalizationService(store)
        unlinked = f"cas://{store.cas.put_bytes(json.dumps({
            '正文': {'kind': 'paragraphs', 'items': ['未审内容'], 'style_id': 'Normal'},
        }, ensure_ascii=False).encode('utf-8'))['sha256']}"
        with self.assertRaisesRegex(FinalizationError, "not_linked_to_run"):
            service.prepare_formal(
                run_id, "complaint", target.name, unlinked,
                qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
            )
        with self.assertRaisesRegex(FinalizationError, "privacy_forbidden_values_required"):
            service.prepare_formal(
                run_id, "complaint", target.name, artifact,
                qc_receipt_refs=refs, forbidden_values=[],
            )
        with self.assertRaisesRegex(FinalizationError, "document_type_contract_mismatch"):
            service.prepare_formal(
                run_id, "defense", target.name, artifact,
                qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
            )
        with self.assertRaisesRegex(FinalizationError, "formal_fills_not_document_check_passed"):
            service.prepare_formal(
                run_id, "complaint", target.name, artifact,
                qc_receipt_refs=["qc://not-reachable"], forbidden_values=FORBIDDEN,
            )
        prepared = service.prepare_formal(
            run_id, "complaint", target.name, artifact,
            qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
        )
        self.assertEqual(prepared["status"], "NEEDS_FINAL_CHECK")
        self.assertEqual(prepared["style_source"], "default_style")
        staging = Path(prepared["staging_path"])
        preparation = json.loads((staging.parent / "preparation.json").read_text(encoding="utf-8"))
        self.assertEqual(preparation["style_source"], "default_style")
        self.assertNotIn("preparation_hmac", preparation)
        self.assertEqual(preparation["privacy_checked_value_count"], 1)

        # A mismatched forbidden-value list at commit is refused.
        with self.assertRaisesRegex(FinalizationError, "formal_commit_privacy_values_mismatch"):
            service.commit_formal(run_id, forbidden_values=["different-value"])

        result = service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["style_source"], "default_style")
        self.assertEqual(result["final_check"]["status"], "PASS")
        self.assertTrue(target.is_file())
        self.assertEqual(str(target), result["delivery_path"])
        document = Document(str(target))  # python-docx can open the delivery
        self.assertTrue(document.paragraphs)
        self.assertEqual(result["document_receipt"]["output_sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(result["document_receipt"]["privacy_checked_value_count"], 1)
        self.assertIn("receipt_sha256", result["document_receipt"])
        self.assertEqual(store.run(run_id)["status"], "TERMINAL")
        self.assertFalse(staging.exists())
        self.assertFalse((staging.parent / "preparation.json").exists())

    def test_formal_commit_rejects_placeholder_and_forbidden_value_residue(self) -> None:
        # {{...}} fills survive into the file: the real check must refuse them.
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-placeholder", fills_items=["事实与理由", "{{未填占位符}}"],
        )
        complete_graph(runtime, run_id, artifact)
        refs = self.qc_refs(store, run_id, artifact)
        service = FinalizationService(store)
        with self.assertRaisesRegex(WordTemplateError, "placeholder"):
            service.prepare_formal(
                run_id, "complaint", "placeholder.docx", artifact,
                qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
            )

        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-privacy-residue", fills_items=["prior-client-marker 出现在正文"],
        )
        complete_graph(runtime, run_id, artifact)
        refs = self.qc_refs(store, run_id, artifact)
        with self.assertRaisesRegex(WordTemplateError, "privacy_violation"):
            FinalizationService(store).prepare_formal(
                run_id, "complaint", "privacy.docx", artifact,
                qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
            )

    def test_formal_user_template_is_used_when_it_covers_the_type(self) -> None:
        store, runtime, run_id, artifact = self.make_run("formal_document", "matter-user-template")
        complete_graph(runtime, run_id, artifact)
        refs = self.qc_refs(store, run_id, artifact)
        template_root = self.root / "user-templates"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        service = FinalizationService(store)
        target = store.state_root / "deliveries" / run_id / "complaint.docx"
        prepared = service.prepare_formal(
            run_id, "complaint", target.name, artifact,
            qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
        )
        self.assertEqual(prepared["status"], "NEEDS_FINAL_CHECK")
        self.assertEqual(prepared["style_source"], "user_template")
        preparation = json.loads(
            (Path(prepared["staging_path"]).parent / "preparation.json").read_text(encoding="utf-8"),
        )
        self.assertEqual(preparation["template_id"], "complaint-v1")
        self.assertIsNotNone(preparation["template_sha256"])
        committed = service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(committed["status"], "PASS")
        self.assertEqual(committed["style_source"], "user_template")
        self.assertTrue(target.is_file())

    def test_formal_commit_recovers_after_crash_between_rename_and_commit(self) -> None:
        store, runtime, run_id, artifact = self.make_run("formal_document", "matter-crash-recovery")
        complete_graph(runtime, run_id, artifact)
        refs = self.qc_refs(store, run_id, artifact)
        service = FinalizationService(store)
        prepared = service.prepare_formal(
            run_id, "complaint", "crash-recovery.docx", artifact,
            qc_receipt_refs=refs, forbidden_values=FORBIDDEN,
        )
        staging = Path(prepared["staging_path"])
        manifest_path = staging.parent / "preparation.json"
        preparation = json.loads(manifest_path.read_text(encoding="utf-8"))
        target = store.state_root / "deliveries" / run_id / "crash-recovery.docx"

        # Crash before rename but with a leftover target: refused, nothing lost.
        target.parent.mkdir(parents=True)
        target.write_bytes(staging.read_bytes())
        with self.assertRaisesRegex(FinalizationError, "output_exists_refused"):
            service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(store.run(run_id)["status"], "RUNNING")
        target.unlink()

        # Crash after rename: commit verifies the delivered file and recovers.
        os.rename(staging, target)
        self.assertFalse(staging.exists())
        self.assertTrue(target.is_file())
        self.assertEqual(store.run(run_id)["status"], "RUNNING")
        result = service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(store.run(run_id)["status"], "TERMINAL")
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), preparation["output_sha256"])
        self.assertFalse(manifest_path.exists())

    def test_finalization_readiness_is_informational_with_default_style_fallback(self) -> None:
        store = MatterStore(self.root / "readiness-state")
        RuntimeFixture(store)
        service = FinalizationService(store)
        without_templates = service.readiness()
        self.assertEqual(without_templates["status"], "PASS")
        self.assertTrue(without_templates["default_style_fallback"])
        self.assertEqual(set(without_templates["template_available"]), set(DOCUMENT_TYPES))
        self.assertFalse(any(without_templates["template_available"].values()))
        template_root = self.root / "readiness-word"
        template_root.mkdir()
        build_templates(template_root)
        os.environ["LH_WORD_TEMPLATE_ROOT"] = str(template_root)
        with_templates = service.readiness()
        self.assertEqual(with_templates["status"], "PASS")
        self.assertTrue(all(with_templates["template_available"].values()))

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

    def test_public_entry_reaches_two_step_formal_finalization(self) -> None:
        store, runtime, run_id, artifact = self.make_run(
            "formal_document", "matter-public-formal",
            request_changes={"interaction_mode": "BENCHMARK"},
        )
        complete_graph(runtime, run_id, artifact)
        qc_refs = self.qc_refs(store, run_id, artifact)
        prepare_command = {
            "schema_version": "1.0", "run_id": run_id, "document_type": "complaint",
            "output_name": "public-complaint.docx",
            "fills_ref": artifact,
            "qc_receipt_refs": qc_refs, "forbidden_values": FORBIDDEN,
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
        application.manuals = ManualService(store.state_root, repository_root=manual_repository)
        with (
            patch("harness.public_entry.service", return_value=application),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(public_main(["--prepare-formal-json", str(prepare_path)]), 0)
        prepared = json.loads(output.getvalue())
        self.assertEqual(prepared["status"], "NEEDS_FINAL_CHECK", prepared)
        self.assertEqual(prepared["style_source"], "default_style")
        commit_path = self.root / "commit.json"
        commit_path.write_text(json.dumps({
            "schema_version": "1.0", "run_id": run_id, "forbidden_values": FORBIDDEN,
        }, ensure_ascii=False), encoding="utf-8")
        with (
            patch("harness.public_entry.service", return_value=application),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(public_main(["--commit-formal-json", str(commit_path)]), 0)
        committed = json.loads(output.getvalue())
        self.assertEqual(committed["status"], "PASS")
        self.assertEqual(application.status(run_id)["run"]["status"], "TERMINAL")
        self.assertIsNotNone(application.status(run_id)["terminal_result"])
        delivery = store.state_root / "deliveries" / run_id / "public-complaint.docx"
        self.assertTrue(delivery.is_file())
        self.assertTrue(Document(str(delivery)).paragraphs)


if __name__ == "__main__":
    unittest.main()
