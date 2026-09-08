from __future__ import annotations

import json
import io
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT / "tools/workflow-tools/harness"))
sys.path.insert(0, str(ROOT / "tools/activation"))

from harness import public_entry  # noqa: E402
from harness.application_service import ApplicationService  # noqa: E402
from harness.host_adapter import (  # noqa: E402
    HostAdapterUnavailable,
    HostDispatchBroker,
    HostProbe,
    WorkBuddyHostAdapter,
)
from harness.matter_store import MatterConflictError, _hash  # noqa: E402
from tests.helpers.sanitized_fixture import sanitized_bundle
from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request  # noqa: E402
from activation_controller import (  # noqa: E402
    ActivationController,
    canonical as activation_canonical,
    gate_registry,
    seal as activation_seal,
    sha256 as activation_sha256,
    signed_gate_report,
    signed_incident_signal,
)


def request(**changes: object) -> dict[str, object]:
    changes.setdefault("materials_manifest_ref", None)  # s2 default differs from the generic baseline
    return baseline_request(**changes)


def accepted_manifest(service: ApplicationService, matter_id: str, segments: list[dict[str, object]]) -> str:
    source_hashes = sorted({
        str(segment["artifact_ref"])[6:] for segment in segments
        if str(segment.get("artifact_ref", "")).startswith("cas://")
    })
    seed = {
        "schema_version": "1.0", "manifest_id": f"manifest-{matter_id}", "matter_id": matter_id,
        "source_hashes": source_hashes, "segments": segments, "expected_count": len(segments),
        "accounted_count": len(segments), "usable_count": len(segments), "unusable_count": 0,
        "coverage_complete": True, "open_gaps": [],
    }
    manifest = seed | {"manifest_hash": _hash(seed)}
    artifact_hash = str(service.store.cas.put_bytes(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8"))["sha256"])
    service.store.record_provider_receipt(
        task_id=f"material-{matter_id}", matter_id=matter_id, operation="MATERIAL_INGEST",
        input_hash=_hash({"matter_id": matter_id}), artifact_hash=artifact_hash,
        outcome="PASS", receipt=manifest,
    )
    return f"cas://{artifact_hash}"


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
            hashlib.sha256(json.dumps(
                visible_items, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")).hexdigest(),
            proposal["task_plan"]["proposed_tasks_hash"],
        )
        with closing(sqlite3.connect(self.service.store.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0], 0)
        receipt = self.decide_initial(self.service, proposal)
        self.assertEqual(receipt["status"], "CLOSED_BLOCK")
        self.assertEqual(receipt["reason"], "no_qualified_workbuddy_host")
        run_id = receipt["start_receipt"]["run_id"]
        self.assertEqual(self.service.status(run_id)["nodes"][0]["state"], "PENDING")
        self.assertEqual(receipt["start_receipt"]["nodes"][0]["role_id"], "case-conductor")

    def test_ready_host_obeys_manual_and_finalization_readiness(self) -> None:
        state_root = Path(self.temporary.name) / "ready-state"
        service = ApplicationService(state_root, host_adapter=ReadyAdapter())
        accepted = self.decide_initial(
            service, service.start(request(task_id="accepted", matter_id="accepted")),
        )
        self.assertEqual(accepted["status"], "CLOSED_BLOCK")
        self.assertEqual(accepted["reason"], "qualified_host_release_identity_missing")
        self.assertFalse(accepted["dispatch_ready"])
        self.assertFalse(accepted["production_ready"])
        self.assertFalse(accepted["production_readiness"]["activation_performed"])
        self.assertIn(accepted["production_readiness"]["reason"], accepted["open_gaps"])

        service.finalization.readiness = lambda: {  # type: ignore[method-assign]
            "status": "CLOSED_BLOCK", "reason": "ten_user_word_templates_missing",
        }
        document_contract_ref = RuntimeFixture(service.store).document_contract_ref()
        formal = self.decide_initial(service, service.start(request(
            task_id="formal-block", matter_id="formal-block", output_type="formal_document",
            document_contract_ref=document_contract_ref,
        )))
        self.assertEqual(formal["status"], "CLOSED_BLOCK")
        self.assertEqual(formal["reason"], "ten_user_word_templates_missing")
        self.assertFalse(formal["production_ready"])
        formal_next = service.next_dispatch(formal["start_receipt"]["run_id"])
        self.assertEqual(formal_next["status"], "CLOSED_BLOCK")
        self.assertEqual(formal_next["reason"], "ten_user_word_templates_missing")

        run_id = accepted["start_receipt"]["run_id"]
        for blocked in (
            service.advance(run_id),
            service.next_dispatch(run_id),
            service.evaluate_qc({
                "schema_version": "1.0", "run_id": run_id,
                "plane": "runtime_integrity", "artifact_refs": ["cas://" + "a" * 64],
            }),
            service.finalize_nonformal({
                "schema_version": "1.0", "run_id": run_id,
                "artifact_ref": "cas://" + "a" * 64, "open_gaps": [],
            }),
            service.prepare_formal({
                "schema_version": "1.0", "run_id": run_id, "document_type": "complaint",
                "output_name": "blocked.docx", "fills_ref": "cas://" + "a" * 64,
                "qc_receipt_refs": [], "forbidden_values": [],
            }),
            service.commit_formal({
                "schema_version": "1.0", "run_id": run_id, "visual_receipt": {},
            }),
        ):
            self.assertEqual(blocked["status"], "CLOSED_BLOCK")
            self.assertEqual(blocked["reason"], "qualified_host_release_identity_missing")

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
        context = sanitized_bundle(service.store, matter_id=matter_id)
        manifest_ref = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return manifest_ref

    def test_production_readiness_consumes_real_external_activation_and_host_identity(self) -> None:
        state_root = Path(self.temporary.name) / "activation-state"
        service = ApplicationService(state_root)
        runtime = RuntimeFixture(service.store)
        service.host_adapter = runtime.adapter
        service.host_broker = HostDispatchBroker(service.store, runtime.adapter)
        probe = runtime.adapter.probe()
        self.assertTrue(probe.ready)
        assert probe.release_envelope_hash and probe.installed_tree_sha256
        gate_owner_keys = {
            owner: (
                f"{owner}-runtime-key-v1",
                hashlib.sha256(f"runtime-gate-owner:{owner}".encode()).digest(),
            )
            for owner in set(gate_registry().values())
        }
        publisher_key = b"runtime-publisher-key-at-least-32-bytes"
        consumption_key = b"runtime-consumption-key-at-least-32-bytes"
        controller = ActivationController(gate_owner_keys, publisher_key, consumption_key)
        reports = state_root / "activation/reports"
        reports.mkdir(parents=True)
        for phase in ("PRE", "LIVE"):
            for gate_id in controller.expected_gates:
                owner = controller.expected_gate_owners[gate_id]
                key_id, key = gate_owner_keys[owner]
                report = signed_gate_report(
                    gate_id, phase, probe.release_envelope_hash, ["e" * 64], owner, key_id, key,
                )
                (reports / f"{phase}-{gate_id}.json").write_bytes(activation_canonical(report))
        ledger = state_root / "activation/activation-ledger.json"
        controller.initialize_ledger(
            ledger, probe.release_envelope_hash, probe.installed_tree_sha256,
        )
        now = datetime.now(UTC)
        command: dict[str, object] = {
            "schema_version": "1.0", "command_id": "runtime-activation-command",
            "idempotency_key": "runtime_activation_000001", "cutover_id": "runtime-cutover",
            "window_id": "runtime-window", "window_starts_at": (now - timedelta(minutes=1)).isoformat(),
            "window_expires_at": (now + timedelta(minutes=5)).isoformat(),
            "release_envelope_hash": probe.release_envelope_hash, "profile_hash": "b" * 64,
            "manual_bundle_generation": 1, "manual_bundle_hash": "c" * 64,
            "authorization_consumption_ref": "runtime-consumption",
            "authorization_consumption_hash": "0" * 64,
            "expected_installed_tree_sha256": probe.installed_tree_sha256,
            "publisher": "ReleasePublisher/v1", "expected_state": "ACTIVATION_READY",
            "issued_at": now.isoformat(), "publisher_signature": "0" * 64,
        }
        consumption: dict[str, object] = {
            "schema_version": "1.0", "receipt_id": "runtime-consumption",
            "authorization_id": "runtime-authorization", "authorization_hash": "a" * 64,
            "nonce": "runtime_consumption_000001", "consumed_at": now.isoformat(),
            "consumer": "ActivationAuthorizationBroker/v1",
            "operation_hash": controller.operation_hash(command), "status": "CONSUMED",
        }
        command["authorization_consumption_hash"] = activation_sha256(activation_canonical(consumption))
        unsigned = {key: value for key, value in command.items() if key != "publisher_signature"}
        command["publisher_signature"] = activation_seal(unsigned, publisher_key)
        controller.activate(
            reports, command, consumption, activation_seal(consumption, consumption_key), ledger,
            lambda current: {
                "schema_version": "1.0", "status": "ACTIVATED",
                "command_id": current["command_id"], "idempotency_key": current["idempotency_key"],
                "installed_tree_sha256": probe.installed_tree_sha256,
                "observed_at": datetime.now(UTC).isoformat(),
            },
        )
        key_path = state_root / "credentials/activation-publisher.key"
        key_path.write_bytes(publisher_key)
        with patch.dict(os.environ, {
            "LH_LEGAL_STATE_ROOT": str(state_root),
            "LH_ACTIVATION_PUBLISHER_VERIFY_KEY": str(key_path),
        }, clear=False):
            ready = service.production_readiness()
            self.assertEqual(ready["status"], "PASS")
            self.assertEqual(ready["activation"]["gate_report_count"], 44)
            service.manuals.readiness = lambda: {"status": "PASS"}  # type: ignore[method-assign]
            started = self.decide_initial(service, service.start(request(
                task_id="activated-run", matter_id="activated-run",
            )))
            self.assertEqual(started["status"], "ACCEPTED")
            self.assertTrue(started["dispatch_ready"])
            self.assertTrue(started["production_ready"])
            run_id = started["start_receipt"]["run_id"]
            dispatch = service.next_dispatch(run_id)
            self.assertEqual(dispatch["status"], "ACCEPTED")
            wrong_tree = HostProbe(
                "READY", probe.build, probe.executable_hash, (), probe.evidence_ref,
                probe.plugin_root_hash, probe.release_envelope_hash, "1" * 64,
            )
            self.assertEqual(
                service._production_readiness(wrong_tree)["status"], "CLOSED_BLOCK",
            )
            original = ledger.read_bytes()
            tampered = json.loads(original)
            tampered["state"] = "ACTIVATION_READY"
            ledger.write_bytes(activation_canonical(tampered))
            self.assertEqual(service.production_readiness()["status"], "CLOSED_BLOCK")
            self.assertEqual(service.next_dispatch(run_id)["status"], "CLOSED_BLOCK")
            ledger.write_bytes(original)

            expansion_request = request(task_id="degraded-expansion", matter_id="degraded-expansion")
            service.store.create_matter("degraded-expansion", "cas://matter")
            expansion_run = runtime.start(expansion_request)
            expansion_node = runtime.one_ready_node(expansion_run["run_id"])
            expansion_result = {
                "schema_version": "1.0", "node_id": expansion_node["node_id"],
                "role_id": expansion_node["role_id"],
                "role_contract_hash": expansion_node["role_contract_hash"],
                "artifacts": [], "claims": [],
                "payload": {
                    "issues": [], "defects": [], "notes": [],
                    "proposed_tasks": [{
                        "task_id": "incident-blocked-expansion",
                        "description": "must not enter degraded graph",
                    }],
                },
                "open_gaps": [],
            }
            expansion_plan = runtime.accept_result(
                expansion_run["run_id"], expansion_result,
            )["result"]["task_plan"]
            pending_initial_request = request(
                task_id="degraded-pending-run", matter_id="degraded-pending-run",
            )
            pending_initial_plan = service.start(pending_initial_request)
            self.assertEqual(pending_initial_plan["status"], "NEEDS_TASK_DECISION")

            incident_key = b"runtime-incident-authority-key-at-least-32-bytes"
            incident_path = state_root / "credentials/incident-authority.key"
            incident_path.write_bytes(incident_key)
            with patch.dict(os.environ, {
                "LH_INCIDENT_AUTHORITY_VERIFY_KEY": str(incident_path),
            }, clear=False):
                degraded = service.record_incident(signed_incident_signal(
                    "runtime-incident-1", probe.release_envelope_hash,
                    probe.installed_tree_sha256, "ALL_LEGAL_TASKS", "P1",
                    ["9" * 64], incident_key,
                ))
            self.assertEqual(degraded["reason"], "production_incident_degraded")
            stopped = service.next_dispatch(run_id)
            self.assertEqual(stopped["reason"], "production_incident_degraded")
            self.assertEqual(stopped["required_action"], "HUMAN_TAKEOVER")
            pending_dispatch = service.next_dispatch(expansion_run["run_id"])
            self.assertEqual(pending_dispatch["reason"], "production_incident_degraded")
            self.assertEqual(pending_dispatch["required_action"], "HUMAN_TAKEOVER")
            with closing(sqlite3.connect(service.store.database_path)) as connection:
                expansion_counts_before = tuple(connection.execute(
                    "SELECT (SELECT COUNT(*) FROM graph_nodes WHERE run_id=?), "
                    "(SELECT MAX(revision) FROM graph_revisions WHERE run_id=?)",
                    (expansion_run["run_id"], expansion_run["run_id"]),
                ).fetchone())
            blocked_expansion = service.decide_task_plan(
                runtime.task_plan_decision(expansion_plan, "ACCEPT"),
            )
            self.assertEqual(blocked_expansion["reason"], "production_incident_degraded")
            self.assertEqual(blocked_expansion["decision_status"], "PENDING")
            self.assertEqual(blocked_expansion["task_plan"]["status"], "proposed_task")
            with closing(sqlite3.connect(service.store.database_path)) as connection:
                expansion_counts_after = tuple(connection.execute(
                    "SELECT (SELECT COUNT(*) FROM graph_nodes WHERE run_id=?), "
                    "(SELECT MAX(revision) FROM graph_revisions WHERE run_id=?)",
                    (expansion_run["run_id"], expansion_run["run_id"]),
                ).fetchone())
            self.assertEqual(expansion_counts_after, expansion_counts_before)
            with closing(sqlite3.connect(service.store.database_path)) as connection:
                counts_before = tuple(connection.execute(
                    "SELECT (SELECT COUNT(*) FROM matters), (SELECT COUNT(*) FROM task_plans), "
                    "(SELECT COUNT(*) FROM runs), (SELECT COUNT(*) FROM graph_nodes)",
                ).fetchone())
            blocked_new_run = self.decide_initial(service, pending_initial_plan)
            self.assertEqual(blocked_new_run["reason"], "production_incident_degraded")
            self.assertEqual(blocked_new_run["required_action"], "HUMAN_TAKEOVER")
            self.assertEqual(blocked_new_run["task_plan"]["status"], "approved")
            self.assertNotIn("start_receipt", blocked_new_run)
            replayed_start = service.start(pending_initial_request)
            self.assertEqual(replayed_start["reason"], "production_incident_degraded")
            unavailable_probe = HostProbe(
                "CLOSED_BLOCK", None, None, ("host_probe_expired",),
                "state://host/host-probe-receipt.json",
            )
            with patch.object(service.host_adapter, "probe", return_value=unavailable_probe):
                degraded_without_host = service.production_readiness()
                self.assertEqual(degraded_without_host["reason"], "production_incident_degraded")
                fresh_start = service.start(request(
                    task_id="degraded-new-run", matter_id="degraded-new-run",
                ))
            self.assertEqual(fresh_start["reason"], "production_incident_degraded")
            self.assertNotIn("task_plan", fresh_start)
            with closing(sqlite3.connect(service.store.database_path)) as connection:
                counts_after = tuple(connection.execute(
                    "SELECT (SELECT COUNT(*) FROM matters), (SELECT COUNT(*) FROM task_plans), "
                    "(SELECT COUNT(*) FROM runs), (SELECT COUNT(*) FROM graph_nodes)",
                ).fetchone())
            self.assertEqual(counts_after, counts_before)
            ledger.write_bytes(original)
            rolled_back = service.production_readiness()
            self.assertEqual(rolled_back["status"], "CLOSED_BLOCK")
            self.assertIn("rollback or monotonic anchor mismatch", rolled_back["detail"])
            ledger.unlink()
            deleted = service.production_readiness()
            self.assertEqual(deleted["status"], "CLOSED_BLOCK")
            self.assertIn("deletion detected", deleted["detail"])
            result_block = service.accept_host_result(
                {"dispatch_id": dispatch["dispatch_id"]}, {},
            )
            self.assertFalse(result_block["accepted"])
            self.assertEqual(result_block["status"], "CLOSED_BLOCK")
            qc_block = service.evaluate_qc({
                "schema_version": "1.0", "run_id": run_id,
                "plane": "runtime_integrity", "artifact_refs": ["cas://" + "a" * 64],
            })
            terminal_block = service.finalize_nonformal({
                "schema_version": "1.0", "run_id": run_id,
                "artifact_ref": "cas://" + "a" * 64, "open_gaps": [],
            })
            self.assertEqual(qc_block["status"], "CLOSED_BLOCK")
            self.assertEqual(terminal_block["status"], "CLOSED_BLOCK")
            self.assertEqual(service.store.host_dispatch(dispatch["dispatch_id"])["state"], "DISPATCHED")

    def test_benchmark_legal_run_can_dispatch_before_activation_but_is_not_production_ready(self) -> None:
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
        self.assertFalse(started["production_ready"])
        self.assertFalse(started["execution_readiness"]["activation_required"])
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
        with self.assertRaisesRegex(ValueError, "signature_invalid"):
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

    def test_actual_wrapper_preflight_uses_configured_plugin_root(self) -> None:
        root = Path(self.temporary.name) / "wrapper"
        root.mkdir()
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
        environment = os.environ.copy()
        environment.update({
            "WORKBUDDY_PLUGIN_ROOT": str(ROOT),
            "LH_LEGAL_STATE_ROOT": str(root / "state"),
            "LH_AUTOMATION_RETIREMENT_POLICY": str(ROOT / "rules/automation-retirement-policy.json"),
            "LH_WORKBUDDY_DB": str(database),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        completed = subprocess.run(
            [sys.executable, "-B", str(ROOT / "skills/legal-harness/run_harness.py"), "--preflight"],
            cwd=ROOT, env=environment, capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
        receipt = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["status"], "CLOSED_BLOCK")
        self.assertEqual(receipt["reason"], "no_qualified_workbuddy_host")

    def test_public_entry_converts_host_unavailability_to_closed_block(self) -> None:
        class UnavailableService:
            @staticmethod
            def next_dispatch(_run_id: str) -> dict[str, object]:
                raise HostAdapterUnavailable("host_probe_receipt_expired")

        output = io.StringIO()
        with patch.object(public_entry, "service", return_value=UnavailableService()), redirect_stdout(output):
            exit_code = public_entry.main(["--next-run", "run-1"])
        self.assertEqual(exit_code, 0)
        receipt = json.loads(output.getvalue())
        self.assertEqual(receipt["status"], "CLOSED_BLOCK")
        self.assertEqual(receipt["reason"], "no_qualified_workbuddy_host")
        self.assertFalse(receipt["production_ready"])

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
            json.dumps(benchmark, sort_keys=True, separators=(",", ":")).encode(),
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
