"""U2 core runtime package: LHRP port, dispatch/evidence migration, aliases, CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT))

from harness.graph_compiler import GraphCompiler  # noqa: E402
from harness.host_adapter import HostDispatchBroker, HostEventImporter  # noqa: E402
from harness.matter_store import MatterStore  # noqa: E402
from legal_harness.contracts.role_contracts import ROLE_CONTRACT_HASHES  # noqa: E402
from legal_harness.runtime import (  # noqa: E402
    RuntimeDispatchService,
    RuntimeErrorCode,
    RuntimeEvidenceImporter,
    RuntimePort,
)
from tests.helpers.runtime_fixture import BROKER_KEY, CORE_KEY, RuntimeFixture, object_hash  # noqa: E402

NOW = datetime.now(UTC) + timedelta(seconds=1)


def request(matter_id: str, task_id: str) -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": task_id, "matter_id": matter_id,
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "u2 runtime test", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": "cas://materials", "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def node_result(store: MatterStore, node: dict[str, object]) -> dict[str, object]:
    artifact = str(store.cas.put_bytes(
        f"u2 output:{node['node_id']}".encode("utf-8"),
    )["sha256"])
    required_outputs = json.loads(str(node["required_outputs_json"]))
    return {
        "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
        "role_contract_hash": node["role_contract_hash"], "artifacts": [],
        "outputs": [
            {"output_kind": kind, "artifact_sha256": artifact} for kind in required_outputs
        ],
        "claims": [],
        "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
        "open_gaps": [],
    }


class U2RuntimePackageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def _fresh(self, name: str):
        store = MatterStore(self.root / f"state-{name}")
        store.create_matter("matter-u2", "cas://profile")
        fixture = RuntimeFixture(store, now=datetime.now(UTC) + timedelta(seconds=1))
        run = fixture.start(request("matter-u2", f"task-u2-{name}"))
        node = store.nodes(run["run_id"])[0]
        return store, fixture, run, node

    def test_runtime_dispatch_service_matches_legacy_broker_wire_shape(self) -> None:
        store, fixture, run, node = self._fresh("dispatch")
        service = RuntimeDispatchService(store, clock=fixture.adapter.clock)
        probe = fixture.adapter.require_ready()
        legacy_input_refs = ["cas://materials"]
        response = service.prepare(
            run["run_id"], node["node_id"],
            input_refs=list(legacy_input_refs), probe_dict=probe.as_dict(),
        )
        self.assertEqual(response["protocol_version"], "LHRP-1")
        self.assertIn("canonical_request", response)
        canonical_request = response["canonical_request"]
        self.assertEqual(canonical_request["dispatch_id"], response["dispatch_id"])
        self.assertEqual(canonical_request["role_contract_hash"], node["role_contract_hash"])
        self.assertEqual(canonical_request["readable_refs"], legacy_input_refs)
        self.assertEqual(
            canonical_request["required_outputs"],
            json.loads(str(node["required_outputs_json"])),
        )
        ticket = response["ticket"]
        self.assertEqual(ticket["role_id"], node["role_id"])
        self.assertIn(ticket["role_id"], ROLE_CONTRACT_HASHES)
        # legacy shim must produce the exact legacy wire shape (separate store/run)
        legacy_store, legacy_fixture, legacy_run, legacy_node = self._fresh("dispatch-legacy")
        legacy = HostDispatchBroker(legacy_store, legacy_fixture.adapter, clock=legacy_fixture.adapter.clock)
        shimmed = legacy.prepare(
            legacy_run["run_id"], legacy_node["node_id"], input_refs=list(legacy_input_refs),
        )
        self.assertEqual(
            set(shimmed),
            {"schema_version", "dispatch_id", "ticket", "ticket_hash", "capability_lease",
             "expires_at", "leaf_policy", "host_probe"},
        )

    def test_evidence_sealing_through_core_importer_matches_legacy(self) -> None:
        store, fixture, run, node = self._fresh("evidence")
        core_importer = RuntimeEvidenceImporter(
            store, core_seal_key=CORE_KEY, clock=fixture.adapter.clock,
        )
        raw_importer = HostEventImporter(
            store, broker_verification_key=BROKER_KEY, core_seal_key=CORE_KEY,
            clock=fixture.adapter.clock,
        )
        raw_importer._core = core_importer
        broker = HostDispatchBroker(store, fixture.adapter, clock=fixture.adapter.clock)
        dispatch = broker.prepare(run["run_id"], node["node_id"], input_refs=["cas://materials"])
        result = node_result(store, node)
        bundle = fixture.success_bundle(dispatch, result)
        accepted = raw_importer.accept(bundle, result)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["status"], "ACCEPTED")
        receipt = accepted["receipt"]
        self.assertEqual(receipt["issued_by"], "LegalHarnessHostBroker")
        self.assertEqual(store.nodes(run["run_id"])[0]["state"], "RESULT_ACCEPTED")

    def test_matter_store_runtime_neutral_aliases_exist(self) -> None:
        store, _, _, _ = self._fresh("aliases")
        for alias in (
            "register_dispatch", "dispatch", "evidence_for_dispatch",
            "seal_evidence", "record_terminal", "apply_node_result",
        ):
            self.assertTrue(callable(getattr(store, alias)), alias)

    def test_dispatch_service_rejects_refs_when_provenance_resolver_denies(self) -> None:
        store, fixture, _, _ = self._fresh("provenance")
        service = RuntimeDispatchService(
            store, clock=fixture.adapter.clock,
            provenance_resolver=lambda ref: "PRIVATE_FORBIDDEN",
        )
        with self.assertRaises(PermissionError):
            service.enforce_ref_provenance("fact_inventory", ["cas://whatever"])

    def test_graph_ir_carries_runtime_version_and_profile(self) -> None:
        compiled = GraphCompiler().compile(
            work_mode="FULL_CASE", output_type="fact_inventory", target_kind=None, open_issues=[],
        )
        self.assertEqual(compiled.ir_version, "LHRP-1")
        self.assertEqual(compiled.runtime_requirement_profile("fact_inventory"), "fact_inventory")

    def test_requirement_profiles_cover_all_output_types_and_forbid_private(self) -> None:
        profiles = json.loads((ROOT / "rules/runtime-requirement-profiles.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(profiles["profiles"]),
            {"fact_inventory", "material_analysis", "legal_research", "formal_document", "decision_brief", "tool_artifact"},
        )
        for profile in profiles["profiles"].values():
            self.assertNotIn("UNSANITIZED_LOCAL_ONLY", profile["allowed_ref_provenance"])
            self.assertNotIn("PRIVATE_FORBIDDEN", profile["allowed_ref_provenance"])

    def test_error_taxonomy_is_stable(self) -> None:
        self.assertEqual(
            {code.value for code in RuntimeErrorCode},
            {"ADAPTER_UNAVAILABLE", "PROBE_FAILED", "CAPABILITY_DOWNGRADE", "TICKET_INVALID",
             "LEASE_EXPIRED", "EVENT_SEQUENCE_INVALID", "RESULT_TRIANGLE_INVALID",
             "TRANSCRIPT_UNVERIFIED", "ROLE_BINDING_INVALID", "TRANSPORT_ERROR",
             "EGRESS_GATE_REJECTED", "CANCELLATION_UNSUPPORTED"},
        )

    def test_generic_cli_preflight_runs(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "legal_harness", "--preflight"],
            cwd=ROOT, capture_output=True, text=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "1.0")

    def test_runtime_port_is_abstract_surface(self) -> None:
        self.assertEqual(
            sorted(RuntimePort.__abstractmethods__),
            ["cancel", "encode_dispatch", "metadata", "probe", "shutdown", "verify_and_normalize"],
        )


if __name__ == "__main__":
    unittest.main()
