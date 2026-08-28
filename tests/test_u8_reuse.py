"""U8: artifact reuse basis, targeted reopen, ManualBundle, handoff contracts."""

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

from harness.matter_store import MatterStore  # noqa: E402
from legal_harness.orchestration.manual_bundle import ManualBundle  # noqa: E402
from legal_harness.orchestration.reuse import REUSE_SCOPES, ReuseBasis  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402


class U8ReuseBasisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.store.create_matter("matter-u8", "cas://profile")
        self.fixture = RuntimeFixture(self.store, now=datetime.now(UTC) + timedelta(seconds=1))
        self.basis = ReuseBasis(self.store)

    def test_scope_vocabulary(self) -> None:
        self.assertEqual(set(REUSE_SCOPES), {"FACTS", "LAW", "STRATEGY", "DOCUMENT", "QC"})

    def test_same_basis_is_reusable_and_change_is_scoped(self) -> None:
        run = self.fixture.start({
            "schema_version": "1.0", "task_id": "t1", "matter_id": "matter-u8",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
            "interaction_mode": "GUIDED", "objective": "u8", "matter_profile_ref": "cas://profile",
            "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
            "resume_run_id": None, "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
            "tool_operation": None, "tool_input_ref": None,
        })
        run_id = run["run_id"]
        facts_basis = self.basis.compute("matter-u8", run_id, "FACTS")
        law_basis = self.basis.compute("matter-u8", run_id, "LAW")
        # unchanged state -> reusable
        self.assertTrue(self.basis.evaluate("matter-u8", run_id, "FACTS", facts_basis)["reusable"])
        self.assertTrue(self.basis.evaluate("matter-u8", run_id, "LAW", law_basis)["reusable"])
        # new knowledge snapshot changes LAW only; FACTS/STRATEGY unchanged
        handle = self.store.cas.put_bytes(b"snapshot-2")["sha256"]
        self.store.record_provider_receipt(
            task_id="knowledge-2", matter_id="matter-u8", operation="KNOWLEDGE_QUERY",
            input_hash="2" * 64, artifact_hash=handle, outcome="PASS",
            receipt={"schema_version": "1.0", "snapshot_id": "snap-2"},
        )
        self.assertFalse(self.basis.evaluate("matter-u8", run_id, "LAW", law_basis)["reusable"])
        self.assertTrue(self.basis.evaluate("matter-u8", run_id, "FACTS", facts_basis)["reusable"])

    def test_invalid_scope_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            self.basis.compute("matter-u8", "run-x", "EVERYTHING")


class U8TargetedReopenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.store.create_matter("matter-r", "cas://profile")
        self.fixture = RuntimeFixture(self.store, now=datetime.now(UTC) + timedelta(seconds=1))

    def test_defect_affected_nodes_derive_from_open_defects(self) -> None:
        run = self.fixture.start({
            "schema_version": "1.0", "task_id": "t1", "matter_id": "matter-r",
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
            "interaction_mode": "GUIDED", "objective": "u8", "matter_profile_ref": "cas://profile",
            "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
            "resume_run_id": None, "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
            "tool_operation": None, "tool_input_ref": None,
        })
        # no defects -> nothing affected
        self.assertEqual(self.store.defect_affected_nodes(run["run_id"]), [])


class U8ManualBundleTests(unittest.TestCase):
    def test_exact_read_reuse_within_run(self) -> None:
        bundle = ManualBundle("run-1")
        locator = {"path": "manuals/a/b.md", "title": "标题", "section_index": 2}
        first = bundle.register_read(
            node_id="issue_frame", locator=locator, document_sha256="a" * 64,
            section_sha256="b" * 64, byte_range=(1024, 4096), source_ref="manuals/a/b.md",
        )
        self.assertFalse(first["reused"])
        second = bundle.register_read(
            node_id="decision_strategy", locator=locator, document_sha256="a" * 64,
            section_sha256="b" * 64, byte_range=(1024, 4096), source_ref="manuals/a/b.md",
        )
        self.assertTrue(second["reused"])
        self.assertEqual(first["read"], second["read"])
        # same locator with different hash is a conflict, never a silent swap
        with self.assertRaises(ValueError):
            bundle.register_read(
                node_id="decision_strategy", locator=locator, document_sha256="c" * 64,
                section_sha256="b" * 64, byte_range=(1024, 4096), source_ref="manuals/a/b.md",
            )

    def test_bundle_is_immutable_after_freeze(self) -> None:
        bundle = ManualBundle("run-2")
        locator = {"path": "manuals/x.md", "title": "t", "section_index": 0}
        bundle.register_read(node_id="n", locator=locator, document_sha256="a" * 64,
                             section_sha256="b" * 64, byte_range=(0, 10), source_ref="manuals/x.md")
        frozen_hash = bundle.freeze()
        self.assertTrue(bundle.frozen)
        self.assertEqual(bundle.bundle_hash(), frozen_hash)
        with self.assertRaises(ValueError):
            bundle.register_read(node_id="n2", locator={"path": "manuals/y.md", "title": "u", "section_index": 1},
                                 document_sha256="a" * 64, section_sha256="b" * 64,
                                 byte_range=(0, 10), source_ref="manuals/y.md")

    def test_bundle_hash_is_deterministic(self) -> None:
        reads = [
            {"node_id": "a", "locator": {"path": "p1", "title": "t", "section_index": 1}},
            {"node_id": "b", "locator": {"path": "p2", "title": "u", "section_index": 2}},
        ]
        hashes = []
        for _ in range(2):
            bundle = ManualBundle("run-x")
            for read in reads:
                bundle.register_read(node_id=read["node_id"], locator=read["locator"],
                                     document_sha256="a" * 64, section_sha256="b" * 64,
                                     byte_range=(0, 10), source_ref=read["locator"]["path"])
            hashes.append(bundle.bundle_hash())
        self.assertEqual(hashes[0], hashes[1])


class U8HandoffContractsTests(unittest.TestCase):
    def test_reviewer_role_contract_is_defect_only(self) -> None:
        role = json.loads((ROOT / "rules/role-contracts/adversarial-review-agent.json").read_text(encoding="utf-8"))
        self.assertEqual(role["role_id"], "adversarial-review-agent")
        # the graph binds the reviewer to a single defects output channel
        from harness.graph_compiler import GraphCompiler
        graph = GraphCompiler().compile(work_mode="FULL_CASE", output_type="fact_inventory",
                                        target_kind=None, open_issues=[])
        qc_node = next(n for n in graph.nodes if n.node_type == "substance_qc")
        self.assertEqual(qc_node.required_outputs, ("defects",))
        self.assertEqual(qc_node.role_id, "adversarial-review-agent")

    def test_issue_ledger_is_single_authority(self) -> None:
        self.assertTrue(callable(MatterStore.issue_ledger))


if __name__ == "__main__":
    unittest.main()
