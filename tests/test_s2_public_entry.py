from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT / "tools/workflow-tools/harness"))

from harness import public_entry  # noqa: E402
from harness.application_service import ApplicationService  # noqa: E402
from harness.host_adapter import HostProbe, WorkBuddyHostAdapter  # noqa: E402
from harness.matter_store import MatterConflictError, _hash  # noqa: E402
from tests.helpers.sanitized_fixture import complete_digital_manifest, sanitized_bundle
from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request  # noqa: E402


def request(**changes: object) -> dict[str, object]:
    changes.setdefault("materials_manifest_ref", None)  # s2 default differs from the generic baseline
    return baseline_request(**changes)


class ReadyAdapter(WorkBuddyHostAdapter):
    def probe(self) -> HostProbe:
        return HostProbe("READY", "test-build", "a" * 64, (), "state://host/host-probe-receipt.json")


class S2PublicEntryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.service = ApplicationService(Path(self.temporary.name) / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def decide_initial(service: ApplicationService, proposal: dict[str, object]) -> dict[str, object]:
        fixture = RuntimeFixture(service.store)
        return service.decide_task_plan(fixture.confirm_initial_decision(proposal["task_plan"]))

    def test_initial_plan_requires_decision_before_graph_exists_or_dispatches(self) -> None:
        proposal = self.service.start(request())
        self.assertEqual(proposal["status"], "NEEDS_TASK_DECISION")
        self.assertEqual(proposal["task_plan"]["status"], "proposed_task")
        visible_items = proposal["task_plan"]["task_items"]
        self.assertEqual(
            _hash(visible_items),
            proposal["task_plan"]["proposed_tasks_hash"],
        )
        with closing(sqlite3.connect(self.service.store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0], 0)
        receipt = self.decide_initial(self.service, proposal)
        self.assertEqual(receipt["status"], "ACCEPTED")
        self.assertIsNone(receipt["reason"])
        run_id = receipt["start_receipt"]["run_id"]
        self.assertEqual(self.service.status(run_id)["nodes"][0]["state"], "PENDING")
        self.assertEqual(receipt["start_receipt"]["nodes"][0]["role_id"], "case-conductor")

    def test_start_without_host_receipt_runs_in_main_session_and_dispatches(self) -> None:
        """SPLIT-LOCAL-3 core case: no qualified host is not a gate.

        The composed shim probes the (missing) host receipt, records the honest
        CLOSED_BLOCK probe, and the run still starts and dispatches — in
        main-session execution mode.
        """
        state_root = Path(self.temporary.name) / "no-host"
        service = ApplicationService(state_root)
        proposal = service.start(request(task_id="main-session", matter_id="main-session"))
        fixture = RuntimeFixture(service.store)
        # The fixture helper writes a synthetic READY receipt for its own runs;
        # remove it so this service truly observes "no host receipt".
        (state_root / "host" / "host-probe-receipt.json").unlink()
        started = service.decide_task_plan(fixture.confirm_initial_decision(proposal["task_plan"]))
        self.assertEqual(started["status"], "ACCEPTED")
        self.assertTrue(started["dispatch_ready"])
        self.assertEqual(started["execution_mode"], "main_session")
        self.assertIsInstance(started["host_probe"], dict)
        self.assertEqual(started["host_probe"]["status"], "CLOSED_BLOCK")
        self.assertIn("host_probe_receipt_missing", started["host_probe"]["reasons"][0])
        run_id = started["start_receipt"]["run_id"]
        dispatch = service.next_dispatch(run_id)
        self.assertEqual(dispatch["status"], "ACCEPTED")
        self.assertEqual(dispatch["execution_mode"], "main_session")
        self.assertTrue(dispatch["ticket"]["input_refs"])

    def test_ready_host_runs_in_host_subsession_mode_with_informational_gaps(self) -> None:
        state_root = Path(self.temporary.name) / "ready-state"
        service = ApplicationService(state_root, host_adapter=ReadyAdapter())
        accepted = self.decide_initial(
            service, service.start(request(task_id="accepted", matter_id="accepted")),
        )
        self.assertEqual(accepted["status"], "ACCEPTED")
        self.assertTrue(accepted["dispatch_ready"])
        self.assertEqual(accepted["execution_mode"], "host_subsession")
        self.assertEqual(accepted["host_probe"]["status"], "READY")
        # A local gap (manuals) is recorded honestly and only affects the
        # dependent part: open_gaps mention it, dispatch is not blocked.
        self.manual_readiness_gap_recorded(service, accepted)
        service.manuals.readiness = lambda: {"status": "PASS"}  # type: ignore[method-assign]
        clean = self.decide_initial(
            service, service.start(request(task_id="clean", matter_id="clean")),
        )
        self.assertEqual(clean["status"], "ACCEPTED")
        self.assertEqual(clean["open_gaps"], [])
        run_id = accepted["start_receipt"]["run_id"]
        dispatch = service.next_dispatch(run_id)
        self.assertEqual(dispatch["status"], "ACCEPTED")
        self.assertEqual(dispatch["execution_mode"], "host_subsession")

    @staticmethod
    def manual_readiness_gap_recorded(service: ApplicationService, started: dict[str, object]) -> None:
        manual_status = service.manuals.readiness().get("status")
        if manual_status != "PASS":
            assert isinstance(started["open_gaps"], list)
            assert any(gap.startswith("manuals:") for gap in started["open_gaps"])

    def test_public_entry_searches_and_reads_production_manuals(self) -> None:
        repo_root = Path(self.temporary.name) / "repo"
        (repo_root / "rules").mkdir(parents=True)
        shutil.copyfile(ROOT / "rules/manual-routing.yaml", repo_root / "rules/manual-routing.yaml")
        manual_path = repo_root / "manuals/10-民事与商事/具体事项/证据手册.md"
        manual_path.parent.mkdir(parents=True)
        manual_path.write_text("# 证据手册\n\n## 证据核对\n\n围绕证据核对材料与来源。\n", encoding="utf-8")
        from harness.manuals import ManualService

        self.service.manuals = ManualService(
            Path(self.temporary.name) / "state", repository_root=repo_root,
        )
        request_path = Path(self.temporary.name) / "search.json"
        request_path.write_text(json.dumps({
            "schema_version": "1.0", "request_id": "search-1", "node_ticket_ref": "ticket-1",
            "query": "证据", "business_area": None, "budget": 2,
        }), encoding="utf-8")
        output = io.StringIO()
        with patch.object(public_entry, "service", return_value=self.service), redirect_stdout(output):
            self.assertEqual(public_entry.main(["--search-manuals-json", str(request_path)]), 0)
        search = json.loads(output.getvalue())
        self.assertEqual(search["status"], "PASS")
        self.assertTrue(search["candidates"])

        self.service.store.create_matter("manual-entry", "cas://matter")
        run = RuntimeFixture(self.service.store).start(request(
            task_id="manual-entry", matter_id="manual-entry", objective="manual read",
        ))
        node_id = self.service.store.nodes(run["run_id"])[0]["node_id"]
        locator_path = Path(self.temporary.name) / "locator.json"
        locator_path.write_text(json.dumps({
            "schema_version": "1.0", "run_id": run["run_id"], "node_id": node_id,
            "locator": search["candidates"][0],
        }, ensure_ascii=False), encoding="utf-8")
        output = io.StringIO()
        with patch.object(public_entry, "service", return_value=self.service), redirect_stdout(output):
            self.assertEqual(public_entry.main(["--read-manual-section-json", str(locator_path)]), 0)
        section = json.loads(output.getvalue())
        self.assertEqual(section["status"], "PASS")
        self.assertEqual(section["section_sha256"], search["candidates"][0]["section_sha256"])
        self.assertTrue(section["text"].startswith("#"))

    def sanitized_manifest_ref(self, service: ApplicationService, matter_id: str) -> str:
        context = sanitized_bundle(service.store, matter_id=matter_id, manifest=complete_digital_manifest(document_id=matter_id))
        manifest_ref = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return manifest_ref

    def test_benchmark_run_starts_and_dispatches_without_any_readiness_gate(self) -> None:
        state_root = Path(self.temporary.name) / "benchmark-state"
        materials_root = Path(self.temporary.name) / "benchmark-materials"
        service = ApplicationService(
            state_root, host_adapter=ReadyAdapter(), material_root=materials_root,
        )
        service.manuals.readiness = lambda: {"status": "PASS"}  # type: ignore[method-assign]
        materials = materials_root / "benchmark-matter"
        materials.mkdir(parents=True)
        (materials / "record.txt").write_text("benchmark material", encoding="utf-8")
        manifest_ref = self.sanitized_manifest_ref(service, "benchmark-matter")
        benchmark = {
            "schema_version": "1.0", "execution_id": "benchmark-execution-1",
            "materials_manifest_ref": manifest_ref, "materials_manifest_hash": manifest_ref[6:],
            "work_mode": "FULL_CASE", "document_type": None, "public_constraints": [],
        }
        benchmark_ref = "cas://" + service.store.cas.put_bytes(
            json.dumps(benchmark, sort_keys=True, separators=(",", ":")).encode(),
        )["sha256"]
        proposal = service.start(request(
            task_id="benchmark-task", matter_id="benchmark-matter",
            interaction_mode="BENCHMARK", materials_manifest_ref=manifest_ref,
            benchmark_execution_ref=benchmark_ref,
        ))
        started = self.decide_initial(service, proposal)
        self.assertEqual(started["status"], "ACCEPTED")
        self.assertTrue(started["dispatch_ready"])
        self.assertEqual(started["execution_mode"], "host_subsession")
        self.assertNotIn("production_readiness", started)
        self.assertNotIn("execution_readiness", started)
        dispatch = service.next_dispatch(started["start_receipt"]["run_id"])
        self.assertEqual(dispatch["status"], "ACCEPTED")

    def test_task_id_is_idempotent_and_conflicting_reuse_is_rejected(self) -> None:
        first = self.service.start(request())
        second = self.service.start(request())
        self.assertEqual(first["task_plan"]["plan_id"], second["task_plan"]["plan_id"])
        with self.assertRaisesRegex(MatterConflictError, "task_plan_request_conflict"):
            self.service.start(request(objective="different"))
        started = self.decide_initial(self.service, first)
        repeated = self.service.start(request())
        self.assertEqual(started["start_receipt"]["run_id"], repeated["start_receipt"]["run_id"])

    def test_signed_plan_revision_replay_tampering_and_cross_matter_are_closed(self) -> None:
        proposal = self.service.start(request(task_id="revise", matter_id="revise"))
        fixture = RuntimeFixture(self.service.store)
        revise = fixture.task_plan_decision(proposal["task_plan"], "REVISE", revised_tasks=["revised scope"])
        revised = self.service.decide_task_plan(revise)
        self.assertEqual(revised["status"], "NEEDS_TASK_DECISION")
        self.assertEqual(revised["task_plan"]["plan_revision"], 2)
        replayed = self.service.decide_task_plan(revise)
        self.assertEqual(replayed["status"], "NEEDS_TASK_DECISION")
        self.assertTrue(replayed["decision_replayed"])

        tampered = dict(fixture.task_plan_decision(revised["task_plan"], "CONFIRM_INITIAL"))
        tampered["proposed_tasks_hash"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "digest_invalid"):
            self.service.decide_task_plan(tampered)
        cross_plan = dict(revised["task_plan"])
        cross_plan["matter_id"] = "another-matter"
        cross = fixture.task_plan_decision(cross_plan, "CONFIRM_INITIAL")
        with self.assertRaisesRegex(MatterConflictError, "binding_mismatch"):
            self.service.decide_task_plan(cross)

    def test_user_accepted_new_task_extends_same_run_at_next_graph_revision(self) -> None:
        request_value = request(task_id="expand", matter_id="expand")
        self.service.store.create_matter("expand", "cas://matter")
        fixture = RuntimeFixture(self.service.store)
        run = fixture.start(request_value)
        node = fixture.one_ready_node(run["run_id"])
        node_result = {
            "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
            "role_contract_hash": node["role_contract_hash"], "artifacts": [], "claims": [],
            "payload": {
                "issues": [], "defects": [], "notes": [],
                "proposed_tasks": [{"task_id": "new-task", "description": "new approved issue"}],
            },
            "open_gaps": [],
        }
        accepted_result = fixture.accept_result(run["run_id"], node_result)
        plan = accepted_result["result"]["task_plan"]
        self.assertEqual(self.service.store.run(run["run_id"])["status"], "WAITING_USER")
        accepted = self.service.decide_task_plan(fixture.task_plan_decision(plan, "ACCEPT"))
        self.assertEqual(accepted["decision_status"], "CONSUMED")
        self.assertEqual(accepted["run"]["run_id"], run["run_id"])
        with closing(sqlite3.connect(self.service.store.database_path)) as connection:
            self.assertEqual(connection.execute(
                "SELECT MAX(revision) FROM graph_revisions WHERE run_id=?", (run["run_id"],),
            ).fetchone()[0], 2)

    def test_tool_provider_and_invalid_requests_are_audited(self) -> None:
        input_value = {
            "schema_version": "1.0", "formula": "SUM_MINOR_UNITS", "inputs": ["1.20", "2.30"],
            "currency": "CNY", "source_refs": ["claim://amount-1"],
        }
        input_hash = self.service.store.cas.put_bytes(json.dumps(input_value, sort_keys=True).encode("utf-8"))["sha256"]
        tool = self.service.start(request(
            task_type="tool", work_mode="FAST_DELIVERY", output_type="tool_artifact",
            matter_profile_ref=None, materials_manifest_ref=None,
            tool_operation="CALCULATE_AMOUNT", tool_input_ref=f"cas://{input_hash}",
        ))
        self.assertEqual(tool["status"], "PASS")
        self.assertEqual(tool["receipt"]["amount_minor_units"], 350)
        with self.assertRaises(ValueError):
            self.service.start(request() | {"PASS": True})
        events = [row["event_type"] for row in self.service.store.activities()]
        self.assertIn("provider_receipt_recorded", events)
        self.assertIn("request_rejected", events)

    def test_actual_wrapper_resolves_configured_plugin_root_and_answers_status(self) -> None:
        root = Path(self.temporary.name) / "wrapper"
        root.mkdir()
        state_root = root / "state"
        database = root / "workbuddy.db"
        connection = sqlite3.connect(database)
        try:
            connection.execute(
                "CREATE TABLE automations(id TEXT,name TEXT,status TEXT,deleted_at TEXT,next_run_at TEXT,permission_mode TEXT)"
            )
            connection.execute("CREATE TABLE automation_runtime_state(automation_id TEXT,running INTEGER)")
            connection.commit()
        finally:
            connection.close()
        from harness.matter_store import MatterStore

        store = MatterStore(state_root)
        store.create_matter("wrapper-run", "cas://matter")
        fixture = RuntimeFixture(store)
        run = fixture.start(request(task_id="wrapper-run", matter_id="wrapper-run"))
        environment = os.environ.copy()
        environment.update({
            "WORKBUDDY_PLUGIN_ROOT": str(ROOT),
            "LH_LEGAL_STATE_ROOT": str(state_root),
            "LH_AUTOMATION_RETIREMENT_POLICY": str(ROOT / "rules/automation-retirement-policy.json"),
            "LH_WORKBUDDY_DB": str(database),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        completed = subprocess.run(
            [sys.executable, "-B", str(ROOT / "skills/legal-harness/run_harness.py"), "--status-run", run["run_id"]],
            cwd=ROOT, env=environment, capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
        receipt = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["run"]["run_id"], run["run_id"])

    def test_public_entry_converts_domain_errors_to_fail_json(self) -> None:
        class FailingService:
            @staticmethod
            def next_dispatch(_run_id: str) -> dict[str, object]:
                raise ValueError("task_plan_state_inconsistent")

        output = io.StringIO()
        with patch.object(public_entry, "service", return_value=FailingService()), redirect_stdout(output):
            exit_code = public_entry.main(["--next-run", "run-1"])
        self.assertEqual(exit_code, 1)
        receipt = json.loads(output.getvalue())
        self.assertEqual(receipt["status"], "FAIL")
        self.assertEqual(receipt["error"], "task_plan_state_inconsistent")

    def test_public_control_commands_return_zero_and_dispatch_real_context(self) -> None:
        service = ApplicationService(Path(self.temporary.name) / "control", host_adapter=ReadyAdapter())
        service.manuals.readiness = lambda: {"status": "PASS"}  # type: ignore[method-assign]
        service.store.create_matter("control", "cas://matter")
        manifest_ref = self.sanitized_manifest_ref(service, "control")
        benchmark = {
            "schema_version": "1.0", "execution_id": "control-benchmark",
            "materials_manifest_ref": manifest_ref, "materials_manifest_hash": manifest_ref[6:],
            "work_mode": "FULL_CASE", "document_type": None, "public_constraints": [],
        }
        benchmark_ref = "cas://" + service.store.cas.put_bytes(
            json.dumps(benchmark, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        )["sha256"]
        run = RuntimeFixture(service.store).start(request(
            task_id="control", matter_id="control", objective="真实任务上下文",
            interaction_mode="BENCHMARK", materials_manifest_ref=manifest_ref,
            benchmark_execution_ref=benchmark_ref,
        ))
        with patch.object(public_entry, "service", return_value=service):
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(public_entry.main(["--status-run", run["run_id"]]), 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "PASS")

            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(public_entry.main(["--next-run", run["run_id"]]), 0)
            dispatch = json.loads(output.getvalue())
            self.assertEqual(dispatch["status"], "ACCEPTED")
            self.assertTrue(dispatch["ticket"]["input_refs"])
            context = json.loads(service.store.cas.read_bytes(dispatch["ticket"]["input_refs"][0][6:]))
            self.assertEqual(context["run"]["request"]["objective"], "真实任务上下文")

            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(public_entry.main(["--advance-run", run["run_id"]]), 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "ACCEPTED")


if __name__ == "__main__":
    unittest.main()
