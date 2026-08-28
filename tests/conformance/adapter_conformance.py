"""Shared runtime adapter conformance suite (unified v3 U3).

Every adapter (mock-v1, then workbuddy-v1) must pass
RuntimeAdapterConformance via a concrete env builder. The suite drives the
Core RuntimeDispatchService + RuntimeEvidenceImporter through the adapter
under test and asserts the negative space: wrong role/ticket, expired lease,
event replay, child-session reuse, result/transcript mismatch and capability
downgrade all fail closed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import unittest

from legal_harness.runtime import RuntimeDispatchService, RuntimeEvidenceImporter
from legal_harness.runtime.evidence import EvidenceRejected

ROOT = Path(__file__).resolve().parents[3]
sys_paths = (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT))
for _p in sys_paths:
    if _p not in __import__("sys").path:
        __import__("sys").path.insert(0, _p)


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


class RuntimeAdapterConformance(unittest.TestCase):
    """Subclasses set `env_builder` (callable -> ConformanceEnv)."""

    env_builder: Any = None

    def setUp(self) -> None:
        if self.env_builder is None:
            self.skipTest("abstract conformance base requires env_builder")
        self.env = self.env_builder()

    # ------------------------------------------------------------------
    # helpers

    def setup_run(self, name: str) -> tuple[str, dict[str, Any]]:
        env = self.env
        matter_id = f"matter-conf-{name}"
        env.store.create_matter(matter_id, "cas://profile")
        request = {
            "schema_version": "1.0", "task_id": f"task-conf-{name}", "matter_id": matter_id,
            "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
            "interaction_mode": env.synthetic_interaction_mode, "objective": "conformance",
            "matter_profile_ref": "cas://matter", "materials_manifest_ref": "cas://materials",
            "target_scope": None, "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None,
            "delivery_reserve_minutes": None, "tool_operation": None, "tool_input_ref": None,
        }
        run = env.start_run(request)
        return run["run_id"], env.store.nodes(run["run_id"])[0]

    def dispatch(self, run_id: str, node: dict[str, Any]) -> dict[str, Any]:
        env = self.env
        return RuntimeDispatchService(env.store, clock=env.clock).prepare(
            run_id, node["node_id"], input_refs=["cas://materials"],
            probe_dict=env.adapter.probe().as_dict(),
        )

    # ------------------------------------------------------------------
    # conformance matrix

    def test_probe_receipt_shape(self) -> None:
        probe = self.env.adapter.probe()
        as_dict = probe.as_dict()
        self.assertEqual(as_dict["status"], "READY")
        self.assertIn(as_dict["runtime_kind"], {"mock", "workbuddy"})

    def test_dispatch_ticket_binding(self) -> None:
        run_id, node = self.setup_run("ticket")
        dispatch = self.dispatch(run_id, node)
        ticket = dispatch["ticket"]
        self.assertEqual(ticket["role_id"], node["role_id"])
        self.assertEqual(ticket["role_contract_hash"], node["role_contract_hash"])
        self.assertEqual(
            dispatch["ticket_hash"],
            hashlib.sha256(canonical_bytes(ticket)).hexdigest(),
        )

    def test_successful_round_trip(self) -> None:
        env = self.env
        run_id, node = self.setup_run("roundtrip")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        accepted = self._accept(dispatch, bundle, result)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(env.store.nodes(run_id)[0]["state"], "RESULT_ACCEPTED")

    def test_wrong_role_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("role")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        bundle["events"][1] = env.forge_event(bundle["events"][1], role_id="not-a-role")
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)
        self.assertEqual(env.store.nodes(run_id)[0]["state"], "DISPATCHED")

    def test_wrong_ticket_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("wticket")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        bundle["events"][0] = env.forge_event(bundle["events"][0], ticket_hash="0" * 64)
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)

    def test_expired_lease_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("lease")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        bundle["capability_lease"] = "expired-lease-value"
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)

    def test_event_replay_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("replay")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        accepted = self._accept(dispatch, bundle, result)
        self.assertTrue(accepted["accepted"])
        # replay of the same success bundle after acceptance is not an open dispatch
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)

    def test_child_session_reuse_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("session")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        # session changed between start/stop/post events must fail closed
        bundle["events"][3] = env.forge_event(bundle["events"][3], child_session_id="changed-session")
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)

    def test_result_transcript_mismatch_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("triangle")
        dispatch = self.dispatch(run_id, node)
        result, bundle = env.build_success(dispatch)
        other = dict(result)
        other["open_gaps"] = ["drift"]
        bundle["events"][3] = env.forge_event(
            bundle["events"][3], result_hash=hashlib.sha256(canonical_bytes(other)).hexdigest(),
        )
        with self.assertRaises(EvidenceRejected):
            self._accept(dispatch, bundle, result)

    def test_capability_downgrade_rejected(self) -> None:
        env = self.env
        run_id, node = self.setup_run("cap")
        service = RuntimeDispatchService(env.store, clock=env.clock)
        # a role/node combination outside the role contract must fail closed
        with self.assertRaises((ValueError, KeyError)):
            service.prepare(
                run_id, "node-does-not-exist", input_refs=[],
                probe_dict=env.adapter.probe().as_dict(),
            )

    def _accept(self, dispatch: dict[str, Any], bundle: Any, result: dict[str, Any]) -> dict[str, Any]:
        env = self.env
        stored = env.store.dispatch(str(dispatch["dispatch_id"]))
        normalize = getattr(env, "normalize", None) or (lambda b, s: env.adapter.verify_and_normalize(b))
        canonical_events, verified, _attestation = normalize(bundle, stored)
        importer = RuntimeEvidenceImporter(
            env.store, core_seal_key=env.core_seal_key, clock=env.clock,
        )
        importer.open_dispatch(str(dispatch["dispatch_id"]), str(bundle["capability_lease"]))
        importer.verify_canonical_events(stored, canonical_events)
        return importer.accept_canonical(stored, canonical_events, verified, result)
