"""U4: WorkBuddy adapter parity, conformance and target composition."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import json  # noqa: E402

from harness.host_adapter import (  # noqa: E402
    HostDispatchBroker,
    HostEventImporter,
    WorkBuddyHostAdapter,
)
from harness.matter_store import MatterStore  # noqa: E402
from legal_harness.runtime import RuntimeEvidenceImporter  # noqa: E402
from legal_harness_adapters.workbuddy_v1 import WorkBuddyAdapter  # noqa: E402
from tests.conformance.adapter_conformance import RuntimeAdapterConformance  # noqa: E402
from tests.helpers.runtime_fixture import (  # noqa: E402
    BROKER_KEY,
    CORE_KEY,
    RuntimeFixture,
)


def request(matter_id: str, task_id: str) -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": task_id, "matter_id": matter_id,
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "u4 parity", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": "cas://materials", "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def node_result(store: MatterStore, node: dict[str, object]) -> dict[str, object]:
    artifact = str(store.cas.put_bytes(
        f"u4 output:{node['node_id']}".encode("utf-8"),
    )["sha256"])
    required_outputs = json.loads(str(node["required_outputs_json"]))
    return {
        "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
        "role_contract_hash": node["role_contract_hash"], "artifacts": [],
        "outputs": [{"output_kind": kind, "artifact_sha256": artifact} for kind in required_outputs],
        "claims": [],
        "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
        "open_gaps": [],
    }


def _fresh(root: Path, name: str):
    store = MatterStore(root / f"state-{name}")
    store.create_matter("matter-u4", "cas://profile")
    fixture = RuntimeFixture(store, now=datetime.now(UTC) + timedelta(seconds=1))
    run = fixture.start(request("matter-u4", f"task-u4-{name}"))
    node = store.nodes(run["run_id"])[0]
    return store, fixture, run, node


class U4WorkBuddyAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_legacy_shim_and_generic_importer_produce_parity(self) -> None:
        # path A: legacy shim (HostEventImporter)
        store_a, fixture_a, run_a, node_a = _fresh(self.root, "a")
        broker_a = HostDispatchBroker(store_a, fixture_a.adapter, clock=fixture_a.adapter.clock)
        dispatch_a = broker_a.prepare(run_a["run_id"], node_a["node_id"], input_refs=["cas://materials"])
        result_a = node_result(store_a, node_a)
        bundle_a = fixture_a.success_bundle(dispatch_a, result_a)
        importer_a = HostEventImporter(
            store_a, broker_verification_key=BROKER_KEY, core_seal_key=CORE_KEY,
            clock=fixture_a.adapter.clock,
        )
        accepted_a = importer_a.accept(bundle_a, result_a)

        # path B: WorkBuddyAdapter (raw→canonical) + generic Core importer
        from legal_harness_adapters.workbuddy_v1 import WorkBuddyAdapter

        store_b, fixture_b, run_b, node_b = _fresh(self.root, "b")
        broker_b = HostDispatchBroker(store_b, fixture_b.adapter, clock=fixture_b.adapter.clock)
        dispatch_b = broker_b.prepare(run_b["run_id"], node_b["node_id"], input_refs=["cas://materials"])
        result_b = node_result(store_b, node_b)
        bundle_b = fixture_b.success_bundle(dispatch_b, result_b)
        adapter = WorkBuddyAdapter(None, broker_verification_key=BROKER_KEY, clock=fixture_b.adapter.clock)
        stored_b = store_b.dispatch(str(dispatch_b["dispatch_id"]))
        canonical_events, verified = adapter.verify_and_normalize(bundle_b, dispatch_view=stored_b)
        core_importer = RuntimeEvidenceImporter(
            store_b, core_seal_key=CORE_KEY, clock=fixture_b.adapter.clock,
        )
        core_importer.open_dispatch(str(dispatch_b["dispatch_id"]), str(bundle_b["capability_lease"]))
        core_importer.verify_canonical_events(stored_b, canonical_events)
        accepted_b = core_importer.accept_canonical(stored_b, canonical_events, verified, result_b)

        # compare: terminal status, node state, receipt bindings that are
        # invariant across independently generated dispatch identities
        self.assertEqual(accepted_a["status"], accepted_b["status"])
        self.assertEqual(accepted_a["accepted"], accepted_b["accepted"])
        receipt_a, receipt_b = accepted_a["receipt"], accepted_b["receipt"]
        for field in ("schema_version", "role_id", "contract_hash",
                      "result_hash", "issued_by"):
            self.assertEqual(receipt_a[field], receipt_b[field], field)
        # child_session_id embeds the independently generated dispatch id;
        # parity requires the same single-session shape, not the same value
        self.assertEqual(receipt_a["child_session_id"].count("-dispatch-"), 1)
        self.assertEqual(receipt_b["child_session_id"].count("-dispatch-"), 1)
        self.assertEqual(len(receipt_a["host_event_hashes"]), len(receipt_b["host_event_hashes"]))
        self.assertEqual(
            store_a.nodes(run_a["run_id"])[0]["state"],
            store_b.nodes(run_b["run_id"])[0]["state"],
        )
        from legal_harness_adapters.workbuddy_v1.adapter import MAPPING_VERSION

        self.assertEqual(MAPPING_VERSION, "workbuddy-v1")
        # replay rejection parity: both dispatches are closed after acceptance
        with self.assertRaises(Exception):
            importer_a.accept(bundle_a, result_a)
        with self.assertRaises(Exception):
            core_importer.accept_canonical(stored_b, canonical_events, verified, result_b)

    def test_target_composition_env_conflict_fails_closed(self) -> None:
        from unittest.mock import patch

        from targets.workbuddy.composition import resolve_env

        with patch.dict("os.environ", {"LH_WORKBUDDY_PLUGIN_ROOT": "/a", "WORKBUDDY_PLUGIN_ROOT": "/b"}):
            with self.assertRaisesRegex(ValueError, "workbuddy_env_conflict"):
                resolve_env("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT")
        with patch.dict("os.environ", {"LH_WORKBUDDY_PLUGIN_ROOT": "/same", "WORKBUDDY_PLUGIN_ROOT": "/same"}):
            self.assertEqual(resolve_env("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT"), "/same")
        with patch.dict("os.environ", {"WORKBUDDY_PLUGIN_ROOT": "/legacy-only"}):
            self.assertEqual(resolve_env("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT"), "/legacy-only")
        with patch.dict("os.environ", {"LH_WORKBUDDY_PLUGIN_ROOT": "/new-only"}):
            self.assertEqual(resolve_env("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT"), "/new-only")

    def test_target_profile_declares_closed_surface(self) -> None:
        profile = json.loads((ROOT / "targets/workbuddy/profile.json").read_text(encoding="utf-8"))
        self.assertEqual(profile["surface"]["user_commands"], ["/legal-harness:legal-harness"])
        self.assertEqual(len(profile["surface"]["agents"]), 5)
        self.assertEqual(profile["surface"]["public_skills"], 0)

    def test_agent_files_match_five_identities(self) -> None:
        agents = sorted(path.stem for path in (ROOT / "agents").glob("*.md"))
        self.assertEqual(agents, [
            "adversarial-review-agent", "case-conductor", "drafting-agent",
            "intake-evidence-agent", "legal-research-agent",
        ])


def build_workbuddy_env():
    temporary = tempfile.TemporaryDirectory()
    store = MatterStore(Path(temporary.name) / "state")
    store.create_matter("matter-conf-bootstrap", "cas://profile")
    now = datetime.now(UTC) + timedelta(seconds=1)
    clock = lambda: now + timedelta(minutes=1)  # noqa: E731
    fixture = RuntimeFixture(store, now=now)
    adapter = WorkBuddyAdapter(fixture.adapter, broker_verification_key=BROKER_KEY, clock=clock)

    def start_run(request):
        return fixture.start(request)

    def build_success(dispatch):
        node = next(
            n for n in store.nodes(dispatch["ticket"]["run_id"])
            if n["node_id"] == dispatch["ticket"]["node_id"]
        )
        result = node_result(store, node)
        bundle = fixture.success_bundle(dispatch, result)
        return result, bundle

    def forge_event(event, **changes):
        import hashlib
        import hmac as hmac_module

        from tests.helpers.runtime_fixture import canonical

        unsigned = {key: value for key, value in event.items() if key != "broker_signature"}
        unsigned.update(changes)
        return unsigned | {
            "broker_signature": hmac_module.new(BROKER_KEY, canonical(unsigned), hashlib.sha256).hexdigest(),
        }

    def normalize(bundle, stored):
        return adapter.verify_and_normalize(bundle, dispatch_view=stored)

    env = _WEnv(
        store=store, adapter=adapter, core_seal_key=CORE_KEY, clock=clock,
        start_run=start_run, synthetic_interaction_mode="GUIDED",
        build_success=build_success, forge_event=forge_event, normalize=normalize,
    )
    env.cleanup = temporary.cleanup
    return env


class _WEnv:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class WorkBuddyAdapterConformance(RuntimeAdapterConformance):
    env_builder = staticmethod(build_workbuddy_env)


if __name__ == "__main__":
    unittest.main()
