from __future__ import annotations

import concurrent.futures
import contextlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.cas_store import CASCorruptionError  # noqa: E402
from harness.graph_compiler import GraphCompiler  # noqa: E402
from harness.matter_store import (  # noqa: E402
    AttemptCapReached,
    MatterConflictError,
    MatterStore,
    StoreCorruptionError,
    _hash,
)
from tests.helpers.runtime_fixture import RuntimeFixture  # noqa: E402


def request(matter_id: str, **changes: object) -> dict[str, object]:
    value: dict[str, object] = {
        "schema_version": "1.0", "task_id": "task-1", "matter_id": matter_id,
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "test", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": None, "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }
    value.update(changes)
    return value


def issue(issue_id: str = "issue-1", impact_axis: str = "FACT") -> dict[str, object]:
    return {
        "issue_id": issue_id, "question": "待核问题", "impact_axis": impact_axis,
        "status": "OPEN", "source_refs": ["cas://source"], "resolution_ref": None,
    }


def claim(
    claim_id: str, proposition: str = "命题", *, source_refs: list[str] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": "1.0", "claim_id": claim_id, "claim_type": "fact",
        "proposition": proposition, "source_refs": source_refs or ["cas://source"], "confidence": 0.8,
        "status": "OPEN",
    }


def result(node: dict[str, object], *, claims: list[dict[str, object]] | None = None,
           artifacts: list[str] | None = None, proposed: bool = False,
           issues: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
        "role_contract_hash": node["role_contract_hash"], "artifacts": artifacts or [],
        "claims": claims or [],
        "payload": {
            "issues": issues or [], "defects": [],
            "proposed_tasks": [{"task_id": "proposal-1", "description": "等待用户决定"}] if proposed else [],
            "notes": [],
        },
        "open_gaps": [],
    }


class S2MatterStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.runtimes: dict[Path, RuntimeFixture] = {}

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def make_store(self, name: str = "state", *, matter_id: str = "matter-1",
                   add_issue: bool = True) -> MatterStore:
        store = MatterStore(self.root / name)
        store.create_matter(matter_id, "cas://profile")
        if add_issue:
            store.add_issue(matter_id, issue())
        return store

    def runtime(self, store: MatterStore) -> RuntimeFixture:
        runtime = self.runtimes.get(store.state_root)
        if runtime is None:
            runtime = RuntimeFixture(store)
            self.runtimes[store.state_root] = runtime
        return runtime

    def start(self, store: MatterStore, run_request: dict[str, object]) -> dict[str, object]:
        return self.runtime(store).start(run_request)

    def ready_root(self, store: MatterStore, run_id: str) -> dict[str, object]:
        return self.runtime(store).one_ready_node(run_id)

    def accept(self, store: MatterStore, run_id: str, node_result: dict[str, object], **kwargs: object) -> dict[str, object]:
        return self.runtime(store).accept_result(run_id, node_result, **kwargs)

    def test_wal_strict_integrity_and_cas_dedup_corruption(self) -> None:
        store = self.make_store()
        first = store.cas.put_bytes(b"artifact")
        second = store.cas.put_bytes(b"artifact")
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertTrue(store.integrity_check()["ok"])
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            tables = {row[1]: row[5] for row in connection.execute("PRAGMA table_list")}
        self.assertEqual(tables["matters"], 1)
        store.cas.path_for(str(first["sha256"])).write_bytes(b"corrupt")
        with self.assertRaises(CASCorruptionError):
            store.cas.verify(str(first["sha256"]))
        self.assertFalse(store.integrity_check()["ok"])

    def test_unique_graph_compiler_covers_modes_outputs_and_targets(self) -> None:
        compiler = GraphCompiler()
        open_issues = [issue(impact_axis="RULE")]
        hashes: set[str] = set()
        for mode in ("FULL_CASE", "FAST_DELIVERY"):
            for output in ("fact_inventory", "legal_research", "material_analysis", "formal_document"):
                graph = compiler.compile(work_mode=mode, output_type=output, target_kind=None, open_issues=open_issues)
                self.assertTrue(graph.nodes)
                self.assertFalse(any("batch" in node.node_type for node in graph.nodes))
                if output == "formal_document":
                    self.assertEqual(sum(node.capability == "LEGAL_RESEARCH" for node in graph.nodes), 1)
                hashes.add(graph.graph_hash)
        for target in ("issue", "amount", "evidence", "document", "paragraph", "claim"):
            output = "formal_document" if target in {"document", "paragraph", "claim"} else "material_analysis"
            graph = compiler.compile(work_mode="TARGETED_ISSUE", output_type=output, target_kind=target, open_issues=open_issues)
            self.assertTrue(graph.nodes)
            if output == "formal_document":
                self.assertEqual(sum(node.capability == "LEGAL_RESEARCH" for node in graph.nodes), 1)
        recovered = compiler.compile(
            work_mode="RECOVER_RUN", output_type="formal_document", target_kind=None,
            open_issues=open_issues, parent_output_type="formal_document",
        )
        self.assertTrue(all(node.node_id.startswith("recover_") for node in recovered.nodes))
        self.assertEqual(sum(node.capability == "LEGAL_RESEARCH" for node in recovered.nodes), 1)

        no_issue_formal = compiler.compile(
            work_mode="FULL_CASE", output_type="formal_document", target_kind=None, open_issues=[],
        )
        self.assertEqual(sum(node.capability == "LEGAL_RESEARCH" for node in no_issue_formal.nodes), 1)
        self.assertGreater(len(hashes), 3)

    def test_node_input_context_carries_request_dependencies_and_approved_task(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1", objective="核对施工价款"))
        root = self.ready_root(store, run["run_id"])
        root_refs = store.node_input_refs(run["run_id"], root["node_id"])
        self.assertIn("cas://profile", root_refs)
        root_context = json.loads(store.cas.read_bytes(root_refs[0][6:]))
        self.assertEqual(root_context["run"]["request"]["objective"], "核对施工价款")
        self.assertEqual(root_context["matter"]["profile_ref"], "cas://profile")
        artifact = store.cas.put_bytes(b"root output")
        self.accept(
            store, run["run_id"],
            result(root, artifacts=[str(artifact["sha256"])], proposed=True),
        )
        dependent = self.ready_root(store, run["run_id"])
        dependent_refs = store.node_input_refs(run["run_id"], dependent["node_id"])
        self.assertIn(f"cas://{artifact['sha256']}", dependent_refs)
        dependent_context = json.loads(store.cas.read_bytes(dependent_refs[0][6:]))
        self.assertTrue(dependent_context["dependency_result_refs"])

        plan = store.propose_expansion_task_plan(run["run_id"])
        assert plan is not None
        accepted = store.decide_task_plan(self.runtime(store).task_plan_decision(plan, "ACCEPT"))
        self.assertEqual(accepted["status"], "CONSUMED")
        expansion = next(
            node for node in store.nodes(run["run_id"])
            if node["node_id"].startswith("approved_task_")
            and node["node_id"].endswith("_issue_frame")
        )
        expansion_context = json.loads(store.cas.read_bytes(store.node_input_refs(
            run["run_id"], expansion["node_id"],
        )[0][6:]))
        self.assertEqual(expansion_context["approved_task"]["description"], "等待用户决定")

    def test_direct_business_refs_are_validated_and_leaf_readable(self) -> None:
        store = self.make_store("business-refs", matter_id="business-refs", add_issue=False)
        runtime = self.runtime(store)
        base_ref = f"cas://{store.cas.put_bytes(b'base document')['sha256']}"
        content_ref = f"cas://{store.cas.put_bytes(b'content contract')['sha256']}"
        slot_ref = f"cas://{store.cas.put_bytes(b'slot schema')['sha256']}"
        document_contract = {
            "schema_version": "1.0", "document_type": "complaint",
            "content_contract_ref": content_ref, "expression_profile_key": None,
            "template_id": "complaint-v1", "slot_schema_ref": slot_ref,
            "terminal_owner": "drafting-agent", "qc_rule_ids": [],
        }
        document_ref = f"cas://{store.cas.put_bytes(json.dumps(
            document_contract, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8"))['sha256']}"
        manifest_seed = {
            "schema_version": "1.0", "manifest_id": "business-manifest",
            "matter_id": "business-refs", "source_hashes": [base_ref[6:]],
            "segments": [{"artifact_ref": base_ref}], "expected_count": 1,
            "accounted_count": 1, "usable_count": 1, "unusable_count": 0,
            "coverage_complete": True, "open_gaps": [],
        }
        manifest = manifest_seed | {"manifest_hash": _hash(manifest_seed)}
        manifest_hash = str(store.cas.put_bytes(json.dumps(
            manifest, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8"))["sha256"])
        manifest_ref = f"cas://{manifest_hash}"
        store.record_provider_receipt(
            task_id="business-materials", matter_id="business-refs", operation="MATERIAL_INGEST",
            input_hash=_hash({"business": "materials"}), artifact_hash=manifest_hash,
            outcome="PASS", receipt=manifest,
        )
        benchmark = {
            "schema_version": "1.0", "execution_id": "benchmark-1",
            "materials_manifest_ref": manifest_ref,
            "materials_manifest_hash": manifest_ref[6:], "work_mode": "TARGETED_ISSUE",
            "document_type": "complaint", "public_constraints": [],
        }
        benchmark_ref = f"cas://{store.cas.put_bytes(json.dumps(
            benchmark, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8"))['sha256']}"
        run = runtime.start(request(
            "business-refs", task_id="business-refs", work_mode="TARGETED_ISSUE",
            output_type="formal_document", interaction_mode="BENCHMARK",
            target_scope={"kind": "paragraph", "id": "p-1", "description": None},
            matter_profile_ref="cas://profile", materials_manifest_ref=manifest_ref,
            base_artifact_ref=base_ref, document_contract_ref=document_ref,
            benchmark_execution_ref=benchmark_ref,
        ))
        node = runtime.one_ready_node(run["run_id"])
        readable = store.node_input_refs(run["run_id"], node["node_id"])
        for reference in (
            "cas://profile", manifest_ref, base_ref, document_ref, content_ref, slot_ref, benchmark_ref,
        ):
            self.assertIn(reference, readable)

        drifted_document_contract = document_contract | {"production_ready": False}
        drifted_document_ref = f"cas://{store.cas.put_bytes(json.dumps(
            drifted_document_contract, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8"))["sha256"]}"
        with self.assertRaisesRegex(ValueError, "additionalProperties"):
            runtime.start(request(
                "business-refs", task_id="drifted-document-contract", work_mode="TARGETED_ISSUE",
                output_type="formal_document",
                target_scope={"kind": "paragraph", "id": "p-1", "description": None},
                base_artifact_ref=base_ref, document_contract_ref=drifted_document_ref,
            ))

        with self.assertRaisesRegex(ValueError, "base_artifact_ref_not_available"):
            runtime.start(request(
                "business-refs", task_id="missing-base", work_mode="TARGETED_ISSUE",
                output_type="formal_document",
                target_scope={"kind": "paragraph", "id": "p-1", "description": None},
                base_artifact_ref="cas://" + "0" * 64, document_contract_ref=document_ref,
            ))

    def test_completed_graph_enters_finalization_without_false_terminal(self) -> None:
        store = self.make_store(add_issue=False)
        run = self.start(store, request("matter-1"))
        artifact = store.cas.put_bytes(b"deliverable")
        self.runtime(store).complete_graph(
            run["run_id"],
            lambda node, _: result(node, artifacts=[str(artifact["sha256"])]),
        )
        advanced = store.advance_round(run["run_id"])
        self.assertEqual(advanced["phase"], "FINALIZATION")
        self.assertEqual(advanced["status"], "RUNNING")
        self.assertIsNone(store.terminal_result(run["run_id"]))

    def test_v4_active_run_migration_backfills_revision_and_can_expand(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1", task_id="legacy-active"))
        root = self.ready_root(store, run["run_id"])
        self.accept(store, run["run_id"], result(root, proposed=True))
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            connection.execute("DROP TABLE graph_revisions")
            connection.execute("UPDATE metadata SET value='4' WHERE key='schema_version'")
            connection.commit()

        migrated = MatterStore(store.state_root)
        with contextlib.closing(sqlite3.connect(migrated.database_path)) as connection:
            revision = connection.execute(
                "SELECT revision,task_plan_decision_ref FROM graph_revisions WHERE run_id=?",
                (run["run_id"],),
            ).fetchone()
        self.assertEqual(revision, (1, "migration://sealed-existing-graph"))
        plan = migrated.propose_expansion_task_plan(run["run_id"])
        assert plan is not None
        outcome = migrated.decide_task_plan(RuntimeFixture(migrated).task_plan_decision(plan, "ACCEPT"))
        self.assertEqual(outcome["status"], "CONSUMED")
        with contextlib.closing(sqlite3.connect(migrated.database_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT MAX(revision) FROM graph_revisions WHERE run_id=?", (run["run_id"],),
            ).fetchone()[0], 2)

    def test_v5_migration_preserves_dispatch_history_and_rejects_orphan_dispatch(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1", task_id="v5-history"))
        node = self.ready_root(store, run["run_id"])
        dispatch = self.runtime(store).broker.prepare(run["run_id"], node["node_id"], input_refs=[])
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            connection.execute("UPDATE metadata SET value='5' WHERE key='schema_version'")
            connection.commit()
        migrated = MatterStore(store.state_root)
        self.assertEqual(migrated.host_dispatch(str(dispatch["dispatch_id"]))["state"], "DISPATCHED")
        with contextlib.closing(sqlite3.connect(migrated.database_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT value FROM metadata WHERE key='schema_version'",
            ).fetchone()[0], "6")
            graph_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='graph_nodes'",
            ).fetchone()[0]
            dispatch_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='host_dispatches'",
            ).fetchone()[0]
        self.assertIn("'FAILED'", graph_sql)
        self.assertNotIn("UNIQUE(run_id,node_id)", dispatch_sql.replace(" ", ""))

        broken = self.make_store("broken-v5", matter_id="broken-matter")
        broken_run = self.start(broken, request("broken-matter", task_id="broken-v5"))
        broken_node = self.ready_root(broken, broken_run["run_id"])
        with contextlib.closing(sqlite3.connect(broken.database_path)) as connection:
            connection.execute(
                "UPDATE graph_nodes SET state='DISPATCHED' WHERE run_id=? AND node_id=?",
                (broken_run["run_id"], broken_node["node_id"]),
            )
            connection.execute("UPDATE metadata SET value='5' WHERE key='schema_version'")
            connection.commit()
        with self.assertRaisesRegex(StoreCorruptionError, "orphan_dispatched_node"):
            MatterStore(broken.state_root)

    def test_transactional_apply_and_authority_boundaries(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1"))
        node = self.ready_root(store, run["run_id"])
        artifact = store.cas.put_bytes(b"evidence")
        accepted = self.accept(
            store,
            run["run_id"],
            result(
                node,
                claims=[claim("claim-1", source_refs=[f"cas://{artifact['sha256']}"])],
                artifacts=[str(artifact["sha256"])], proposed=True,
            ),
        )
        self.assertTrue(accepted["accepted"])
        self.assertEqual(store.nodes(run["run_id"])[0]["state"], "RESULT_ACCEPTED")
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM proposed_tasks").fetchone()[0], "proposed_task")
        second = self.start(store, request("matter-1", task_id="task-2"))
        second_node = self.ready_root(store, second["run_id"])
        invalid = result(second_node)
        invalid["status"] = "PASS"
        with self.assertRaisesRegex(ValueError, "fields_not_closed"):
            self.accept(store, second["run_id"], invalid)

        authority_store = self.make_store("authority", matter_id="matter-authority", add_issue=False)
        third = self.start(authority_store, request("matter-authority", task_id="task-3"))
        third_node = self.ready_root(authority_store, third["run_id"])
        self.runtime(authority_store).broker.prepare(third["run_id"], third_node["node_id"], input_refs=[])
        unauthorized_result = result(third_node)
        self.runtime(authority_store).bind_required_outputs(third["run_id"], unauthorized_result)
        with self.assertRaisesRegex(ValueError, "host_evidence_not_ready"):
            authority_store.apply_node_result_to_matter(
                third["run_id"], unauthorized_result, host_evidence_id="missing-evidence",
            )

    def test_claim_sources_must_be_ticket_readable_or_current_result_cas(self) -> None:
        store = self.make_store("claim-provenance", matter_id="claim-provenance", add_issue=False)
        readable = f"cas://{store.cas.put_bytes(b'readable evidence')['sha256']}"
        unreadable = f"cas://{store.cas.put_bytes(b'other matter evidence')['sha256']}"

        accepted_run = self.start(store, request("claim-provenance", task_id="claim-readable"))
        accepted_node = self.ready_root(store, accepted_run["run_id"])
        accepted = self.accept(
            store, accepted_run["run_id"],
            result(accepted_node, claims=[claim("claim-readable", source_refs=[readable])]),
            input_refs=[readable],
        )
        self.assertTrue(accepted["accepted"])

        output_run = self.start(store, request("claim-provenance", task_id="claim-current-output"))
        output_node = self.ready_root(store, output_run["run_id"])
        output = store.cas.put_bytes(b"current result evidence")
        accepted = self.accept(
            store, output_run["run_id"],
            result(
                output_node,
                claims=[claim("claim-current-output", source_refs=[f"cas://{output['sha256']}"])],
                artifacts=[str(output["sha256"])],
            ),
        )
        self.assertTrue(accepted["accepted"])

        rejected_run = self.start(store, request("claim-provenance", task_id="claim-unreadable"))
        rejected_node = self.ready_root(store, rejected_run["run_id"])
        with self.assertRaisesRegex(ValueError, "claim_source_ref_not_readable"):
            self.accept(
                store, rejected_run["run_id"],
                result(rejected_node, claims=[claim("claim-unreadable", source_refs=[unreadable])]),
                input_refs=[readable],
            )
        self.assertEqual(store.nodes(rejected_run["run_id"])[0]["state"], "DISPATCHED")
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM claims WHERE claim_id='claim-unreadable'",
            ).fetchone()[0], 0)
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM node_results WHERE run_id=?", (rejected_run["run_id"],),
            ).fetchone()[0], 0)

    def test_node_result_contract_rejects_nested_shape_drift(self) -> None:
        def missing_payload_field(value: dict[str, object]) -> None:
            del value["payload"]["notes"]  # type: ignore[index]

        def extra_payload_field(value: dict[str, object]) -> None:
            value["payload"]["PASS"] = True  # type: ignore[index]

        def malformed_claim(value: dict[str, object]) -> None:
            value["claims"] = [{"schema_version": "1.0", "claim_id": "incomplete"}]

        def extra_claim_field(value: dict[str, object]) -> None:
            unexpected = claim("claim-extra")
            unexpected["unexpected"] = True
            value["claims"] = [unexpected]

        def malformed_issue(value: dict[str, object]) -> None:
            value["payload"]["issues"] = [{  # type: ignore[index]
                "schema_version": "1.0", "issue_id": "issue-invalid", "question": "x",
                "impact_axis": "NOT_AN_AXIS", "status": "OPEN", "source_refs": [],
                "resolution_ref": None,
            }]

        def malformed_defect(value: dict[str, object]) -> None:
            value["payload"]["defects"] = [{  # type: ignore[index]
                "schema_version": "1.0", "defect_id": "defect-invalid", "status": "OPEN",
            }]

        def malformed_notes(value: dict[str, object]) -> None:
            value["payload"]["notes"] = [1]  # type: ignore[index]

        def malformed_open_gaps(value: dict[str, object]) -> None:
            value["open_gaps"] = [""]

        cases = (
            missing_payload_field,
            extra_payload_field,
            malformed_claim,
            extra_claim_field,
            malformed_issue,
            malformed_defect,
            malformed_notes,
            malformed_open_gaps,
        )
        for index, mutate in enumerate(cases):
            with self.subTest(case=mutate.__name__):
                case_matter_id = f"result-contract-{index}"
                case_store = self.make_store(
                    f"result-contract-{index}", matter_id=case_matter_id,
                )
                run = self.start(case_store, request(case_matter_id, task_id=f"schema-{index}"))
                node = self.ready_root(case_store, run["run_id"])
                invalid = result(node)
                mutate(invalid)
                with self.assertRaisesRegex(ValueError, "node_result_contract_invalid"):
                    self.accept(case_store, run["run_id"], invalid)
                self.assertEqual(case_store.nodes(run["run_id"])[0]["state"], "DISPATCHED")

    def test_node_result_required_outputs_are_exact_and_cas_bound(self) -> None:
        mutations = {
            "missing": lambda value, _: value.pop("outputs"),
            "wrong_kind": lambda value, _: value.update({
                "outputs": [{"output_kind": "not-required", "artifact_sha256": value["outputs"][0]["artifact_sha256"]}],
            }),
            "missing_cas": lambda value, _: value.update({
                "outputs": [{"output_kind": value["outputs"][0]["output_kind"], "artifact_sha256": "0" * 64}],
            }),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                matter_id = f"output-{name}"
                case_store = self.make_store(name, matter_id=matter_id, add_issue=False)
                run = self.start(case_store, request(matter_id, task_id=f"task-{name}"))
                node = self.ready_root(case_store, run["run_id"])
                invalid = result(node)
                runtime = self.runtime(case_store)
                runtime.bind_required_outputs(run["run_id"], invalid)
                mutate(invalid, node)
                dispatch = runtime.broker.prepare(run["run_id"], node["node_id"], input_refs=[])
                bundle = runtime.success_bundle(dispatch, invalid)
                with self.assertRaises((ValueError, FileNotFoundError)):
                    runtime.importer.accept(bundle, invalid)
                self.assertNotEqual(case_store.nodes(run["run_id"])[0]["state"], "RESULT_ACCEPTED")

    def test_result_and_expansion_plan_wait_state_commit_atomically(self) -> None:
        store = self.make_store("atomic-plan", matter_id="atomic-plan", add_issue=False)
        run = self.start(store, request("atomic-plan", task_id="atomic-plan"))
        node = self.ready_root(store, run["run_id"])

        def fail_after_plan(point: str) -> None:
            if point == "after_task_plan":
                raise sqlite3.OperationalError("injected plan transaction failure")

        with self.assertRaisesRegex(sqlite3.OperationalError, "plan transaction failure"):
            self.accept(
                store, run["run_id"], result(node, proposed=True),
                fault_injector=fail_after_plan,
            )
        self.assertEqual(store.nodes(run["run_id"])[0]["state"], "DISPATCHED")
        self.assertIsNone(store.pending_task_plan(run["run_id"]))
        self.assertNotEqual(store.run(run["run_id"])["status"], "WAITING_USER")
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM node_results").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM proposed_tasks").fetchone()[0], 0)

    def test_fresh_rule_issue_requires_confirmation_and_adds_bound_law_branch(self) -> None:
        store = self.make_store("rule-expansion", matter_id="rule-expansion", add_issue=False)
        run = self.start(store, request("rule-expansion", task_id="rule-expansion"))
        node = self.ready_root(store, run["run_id"])
        discovered_rule = issue("new-rule", "RULE") | {"schema_version": "1.0"}
        accepted = self.accept(store, run["run_id"], result(node, issues=[discovered_rule]))
        plan = accepted["result"]["task_plan"]
        self.assertEqual(store.run(run["run_id"])["status"], "WAITING_USER")
        self.assertEqual(plan["task_items"][0]["task_kind"], "RULE_ISSUE")
        self.assertEqual(plan["task_items"][0]["issue_id"], "new-rule")
        outcome = store.decide_task_plan(self.runtime(store).task_plan_decision(plan, "ACCEPT"))
        self.assertEqual(outcome["status"], "CONSUMED")
        law_nodes = [
            candidate for candidate in store.nodes(run["run_id"])
            if candidate["node_id"].startswith("approved_task_")
            and candidate["capability"] == "LEGAL_RESEARCH"
        ]
        self.assertEqual(len(law_nodes), 1)
        self.assertEqual(json.loads(law_nodes[0]["issue_ids_json"]), ["new-rule"])

    def test_issue_state_transition_is_versioned(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1"))
        node = self.ready_root(store, run["run_id"])
        resolved = issue() | {"schema_version": "1.0", "status": "RESOLVED", "resolution_ref": "cas://resolution"}
        self.accept(store, run["run_id"], result(node, issues=[resolved]))
        self.assertEqual(store.open_issues("matter-1"), [])
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM issue_history").fetchone()[0], 2)

    def test_cas_precheck_and_disk_full_are_atomic(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1"))
        node = self.ready_root(store, run["run_id"])
        missing = "0" * 64
        before_revision = store.matter("matter-1")["revision"]
        with self.assertRaises(FileNotFoundError):
            self.accept(store, run["run_id"], result(node, artifacts=[missing]))
        self.assertEqual(store.matter("matter-1")["revision"], before_revision)

        fault_run = self.start(store, request("matter-1", task_id="task-disk-full"))
        fault_node = self.ready_root(store, fault_run["run_id"])
        fault_source = store.cas.put_bytes(b"rolled back claim evidence")

        def disk_full(point: str) -> None:
            if point == "before_commit":
                raise sqlite3.OperationalError("database or disk is full")

        with self.assertRaisesRegex(sqlite3.OperationalError, "disk is full"):
            self.accept(
                store,
                fault_run["run_id"],
                result(
                    fault_node,
                    claims=[claim("rolled-back", source_refs=[f"cas://{fault_source['sha256']}"])],
                    artifacts=[str(fault_source["sha256"])],
                ),
                fault_injector=disk_full,
            )
        self.assertEqual(store.nodes(fault_run["run_id"])[0]["state"], "DISPATCHED")
        self.assertEqual(store.matter("matter-1")["revision"], before_revision)
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM claims WHERE claim_id='rolled-back'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM node_results").fetchone()[0], 0)

    def test_process_kill_rolls_back_wal_transaction(self) -> None:
        store = self.make_store()
        run = self.start(store, request("matter-1"))
        worker = ROOT / "tests/helpers/matter_store_kill_worker.py"
        completed = subprocess.run(
            [sys.executable, str(worker), str(store.state_root), run["run_id"]],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(completed.returncode, 73, completed.stderr)
        reopened = MatterStore(store.state_root)
        self.assertEqual(reopened.run(run["run_id"])["status"], "CREATED")
        self.assertTrue(reopened.integrity_check()["ok"])

    def test_concurrent_unique_writes_and_conflict_do_not_overwrite(self) -> None:
        store = self.make_store(add_issue=False)
        runs = [self.start(store, request("matter-1", task_id=f"task-{index}")) for index in range(4)]
        nodes = [self.ready_root(store, run["run_id"]) for run in runs]
        source_ref = f"cas://{store.cas.put_bytes(b'concurrent claim evidence')['sha256']}"

        def apply(index: int) -> object:
            return self.accept(
                store,
                runs[index]["run_id"],
                result(nodes[index], claims=[claim(f"claim-{index}", source_refs=[source_ref])]),
                input_refs=[source_ref],
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(executor.map(apply, range(4)))
        self.assertEqual(len(outcomes), 4)
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM claims").fetchone()[0], 4)

        conflict_runs = [self.start(store, request("matter-1", task_id=f"conflict-{index}")) for index in range(2)]
        conflict_nodes = [self.ready_root(store, run["run_id"]) for run in conflict_runs]

        def conflict(index: int) -> str:
            try:
                self.accept(
                    store,
                    conflict_runs[index]["run_id"],
                    result(
                        conflict_nodes[index],
                        claims=[claim("same-claim", f"value-{index}", source_refs=[source_ref])],
                    ),
                    input_refs=[source_ref],
                )
                return "accepted"
            except MatterConflictError:
                return "conflict"

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(conflict, range(2)))
        self.assertCountEqual(outcomes, ["accepted", "conflict"])

    def test_progress_deadline_recovery_fingerprint_and_attempt_cap(self) -> None:
        store = self.make_store()
        document_contract_ref = self.runtime(store).document_contract_ref()
        parent = self.start(
            store,
            request(
                "matter-1", output_type="formal_document",
                document_contract_ref=document_contract_ref,
            ),
        )
        root = self.ready_root(store, parent["run_id"])
        self.accept(store, parent["run_id"], result(root))
        store.advance_round(parent["run_id"])
        stalled = store.advance_round(parent["run_id"])
        self.assertEqual(stalled["status"], "STALLED_RECOVERABLE")

        recover_request = request(
            "matter-1", task_id="recover-1", work_mode="RECOVER_RUN", output_type="formal_document",
            resume_run_id=parent["run_id"],
            parent_output_contract_ref=self.runtime(store).output_contract_ref(
                "formal_document", document_contract_ref,
            ),
            document_contract_ref=document_contract_ref,
        )
        recovery = self.start(store, recover_request)
        with self.assertRaisesRegex(MatterConflictError, "duplicate_recovery_fingerprint"):
            self.start(store, recover_request | {"task_id": "recover-duplicate"})
        self.assertEqual(recovery["output_type"], parent["output_type"])
        recovery_node = self.ready_root(store, recovery["run_id"])
        self.runtime(store).broker.prepare(recovery["run_id"], recovery_node["node_id"], input_refs=[])
        second_recovery = self.start(store, recover_request | {"task_id": "recover-2"})
        second_node = self.ready_root(store, second_recovery["run_id"])
        with self.assertRaises(AttemptCapReached):
            self.runtime(store).broker.prepare(second_recovery["run_id"], second_node["node_id"], input_refs=[])

        deadline_store = self.make_store("deadline", matter_id="deadline-matter", add_issue=False)
        deadline_document_contract_ref = self.runtime(deadline_store).document_contract_ref()
        deadline_store.add_issue("deadline-matter", issue(impact_axis="RULE"))
        deadline = datetime.now(UTC) + timedelta(minutes=5)
        deadline_run = self.start(
            deadline_store,
            request(
                "deadline-matter", deadline_at=deadline.isoformat(), delivery_reserve_minutes=15,
                output_type="formal_document", document_contract_ref=deadline_document_contract_ref,
            ),
        )
        deadline_root = self.ready_root(deadline_store, deadline_run["run_id"])
        self.accept(deadline_store, deadline_run["run_id"], result(deadline_root))
        material = self.ready_root(deadline_store, deadline_run["run_id"])
        self.accept(deadline_store, deadline_run["run_id"], result(material))
        advanced = deadline_store.advance_round(deadline_run["run_id"])
        self.assertEqual(advanced["phase"], "FINALIZATION")
        self.assertEqual(advanced["status"], "STALLED_RECOVERABLE")
        research = next(node for node in deadline_store.nodes(deadline_run["run_id"]) if node["capability"] == "LEGAL_RESEARCH")
        self.assertEqual(research["state"], "CANCELLED")
        self.assertEqual(self.runtime(deadline_store).ready_nodes(deadline_run["run_id"]), [])

    def test_backup_restore_round_trip_and_nonempty_guard(self) -> None:
        store = self.make_store()
        artifact = store.cas.put_bytes(b"backup-artifact")
        backup_path = self.root / "backup.zip"
        receipt = store.backup(backup_path)
        self.assertTrue(receipt["integrity"]["ok"])
        restored = MatterStore.restore(backup_path, self.root / "restored")
        self.assertEqual(restored.cas.read_bytes(str(artifact["sha256"])), b"backup-artifact")
        self.assertEqual(restored.matter("matter-1")["profile_ref"], "cas://profile")
        nonempty = self.root / "nonempty"
        nonempty.mkdir()
        (nonempty / "keep.txt").write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "restore_target_not_empty"):
            MatterStore.restore(backup_path, nonempty)
        with zipfile.ZipFile(backup_path) as archive:
            self.assertIn("matter-store.sqlite3", archive.namelist())
        corrupt_backup = self.root / "corrupt.zip"
        with zipfile.ZipFile(corrupt_backup, "w") as archive:
            archive.writestr("matter-store.sqlite3", b"not a sqlite database")
        with self.assertRaises(StoreCorruptionError):
            MatterStore.restore(corrupt_backup, self.root / "corrupt-restored")


if __name__ == "__main__":
    unittest.main()
