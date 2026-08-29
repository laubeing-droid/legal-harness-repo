from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.host_adapter import (  # noqa: E402
    HostAdapterUnavailable,
    HostDispatchBroker,
    HostEventImporter,
    HostEvidenceRejected,
    WorkBuddyHostAdapter,
    hash_installer_v1_tree,
    hash_plugin_tree,
)
from harness.matter_store import MatterStore  # noqa: E402
from tests.helpers.runtime_fixture import (  # noqa: E402
    BROKER_KEY,
    CORE_KEY,
    RuntimeFixture,
    canonical,
    object_hash,
)


NOW = datetime.now(UTC) + timedelta(seconds=1)


def host_probe_receipt(
    executable_hash: str, plugin_root_hash: str, installed_tree_sha256: str, **changes: object,
) -> dict[str, object]:
    value: dict[str, object] = {
        "schema_version": "1.0", "receipt_id": "host-probe-1", "status": "READY",
        "build": "5.3.14-qualified", "executable_hash": executable_hash,
        "plugin_root_hash": plugin_root_hash, "release_envelope_hash": "d" * 64,
        "installed_tree_sha256": installed_tree_sha256,
        "qualified_for_production": True, "registry_qualified": True,
        "hooks_complete": True, "hooks_fail_closed": True,
        "restricted_leaf": True, "exact_agent_runtime": True,
        "reasons": [], "observed_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=4)).isoformat(),
    }
    value.update(changes)
    value["host_signature"] = hmac.new(BROKER_KEY, canonical(value), hashlib.sha256).hexdigest()
    return value


def request(matter_id: str = "matter-1", task_id: str = "task-1") -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": task_id, "matter_id": matter_id,
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "host test", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": "cas://materials", "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def result(store: MatterStore, node: dict[str, object]) -> dict[str, object]:
    artifact = str(store.cas.put_bytes(
        f"host output:{node['node_id']}".encode("utf-8"),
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


def signed_event(
    dispatch: dict[str, object], sequence: int, event_type: str, outcome: str, *,
    child_session_id: str | None, result_hash: str | None = None,
    transcript_hash: str | None = None, role_id: str | None = None,
    observed_at: datetime | None = None,
) -> dict[str, object]:
    role = role_id or dispatch["ticket"]["role_id"]
    value: dict[str, object] = {
        "schema_version": "1.0", "event_id": f"event-{dispatch['dispatch_id']}-{sequence}",
        "dispatch_id": dispatch["dispatch_id"], "sequence": sequence,
        "event_type": event_type, "outcome": outcome, "role_id": role, "agent_type": role,
        "child_session_id": child_session_id, "ticket_hash": dispatch["ticket_hash"],
        "result_hash": result_hash, "transcript_hash": transcript_hash,
        "observed_at": ((observed_at or NOW) + timedelta(seconds=sequence)).isoformat(),
    }
    return value | {"broker_signature": hmac.new(BROKER_KEY, canonical(value), hashlib.sha256).hexdigest()}


def success_bundle(store: MatterStore, dispatch: dict[str, object], node_result: dict[str, object], session: str) -> dict[str, object]:
    transcript = store.cas.put_bytes(f"transcript:{session}".encode("utf-8"))["sha256"]
    result_hash = object_hash(node_result)
    opened_at = datetime.fromisoformat(store.host_dispatch(str(dispatch["dispatch_id"]))["created_at"])
    events = [
        signed_event(dispatch, 0, "PreToolUse", "PASS", child_session_id=None, observed_at=opened_at),
        signed_event(dispatch, 1, "SubagentStart", "PASS", child_session_id=session, observed_at=opened_at),
        signed_event(dispatch, 2, "SubagentStop", "PASS", child_session_id=session, observed_at=opened_at),
        signed_event(dispatch, 3, "PostToolUse", "PASS", child_session_id=session, result_hash=result_hash, transcript_hash=str(transcript), observed_at=opened_at),
    ]
    return {
        "schema_version": "1.0", "dispatch_id": dispatch["dispatch_id"],
        "capability_lease": dispatch["capability_lease"], "events": events,
    }


class HostProbeReceiptTests(unittest.TestCase):
    @staticmethod
    def probe_inputs(root: Path) -> tuple[Path, Path, str, str, str]:
        executable = root / "WorkBuddy.exe"
        executable.write_bytes(b"qualified-workbuddy-executable")
        plugin_root = root / "legal-harness"
        plugin_root.mkdir()
        (plugin_root / "plugin.json").write_text('{"name":"legal-harness"}\n', encoding="utf-8")
        return (
            executable,
            plugin_root,
            hashlib.sha256(executable.read_bytes()).hexdigest(),
            hash_plugin_tree(plugin_root),
            hash_installer_v1_tree(plugin_root),
        )

    def test_missing_external_receipt_is_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            adapter = WorkBuddyHostAdapter(Path(temporary), verification_key=BROKER_KEY)
            probe = adapter.probe()
            self.assertFalse(probe.ready)
            self.assertEqual(probe.reasons, ("host_probe_receipt_missing",))
            with self.assertRaises(HostAdapterUnavailable):
                adapter.require_ready()

    def test_host_sealed_ready_receipt_opens_and_tampering_closes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_root = Path(temporary)
            executable, plugin_root, executable_hash, plugin_root_hash, installed_tree = self.probe_inputs(state_root)
            receipt_path = state_root / "host/host-probe-receipt.json"
            receipt_path.parent.mkdir(parents=True)
            receipt = host_probe_receipt(executable_hash, plugin_root_hash, installed_tree)
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            adapter = WorkBuddyHostAdapter(
                state_root,
                verification_key=BROKER_KEY,
                executable_path=executable,
                plugin_root=plugin_root,
                clock=lambda: NOW + timedelta(minutes=1),
            )
            probe = adapter.probe()
            self.assertTrue(probe.ready)
            self.assertEqual(probe.build, "5.3.14-qualified")
            self.assertEqual(probe.evidence_ref, "state://host/host-probe-receipt.json")

            receipt["build"] = "tampered-build"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            tampered = adapter.probe()
            self.assertFalse(tampered.ready)
            self.assertEqual(tampered.reasons, ("host_probe_receipt_signature_invalid",))

    def test_probe_rejects_invalid_window_and_current_binary_or_plugin_drift(self) -> None:
        cases = (
            (
                "non_utc",
                {"observed_at": NOW.astimezone(timezone(timedelta(hours=8))).isoformat()},
                "host_probe_receipt_time_invalid",
            ),
            (
                "future",
                {
                    "observed_at": (NOW + timedelta(minutes=2)).isoformat(),
                    "expires_at": (NOW + timedelta(minutes=4)).isoformat(),
                },
                "host_probe_receipt_from_future",
            ),
            (
                "expired",
                {"expires_at": (NOW + timedelta(seconds=30)).isoformat()},
                "host_probe_receipt_expired",
            ),
            (
                "unbounded_ttl",
                {"expires_at": (NOW + timedelta(minutes=6)).isoformat()},
                "host_probe_receipt_ttl_invalid",
            ),
        )
        for name, changes, reason in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary:
                state_root = Path(temporary)
                executable, plugin_root, executable_hash, plugin_root_hash, installed_tree = self.probe_inputs(state_root)
                receipt_path = state_root / "host/host-probe-receipt.json"
                receipt_path.parent.mkdir(parents=True)
                receipt_path.write_text(
                    json.dumps(host_probe_receipt(executable_hash, plugin_root_hash, installed_tree, **changes)),
                    encoding="utf-8",
                )
                adapter = WorkBuddyHostAdapter(
                    state_root,
                    verification_key=BROKER_KEY,
                    executable_path=executable,
                    plugin_root=plugin_root,
                    clock=lambda: NOW + timedelta(minutes=1),
                )
                self.assertEqual(adapter.probe().reasons, (reason,))

        with tempfile.TemporaryDirectory() as temporary:
            state_root = Path(temporary)
            executable, plugin_root, executable_hash, plugin_root_hash, installed_tree = self.probe_inputs(state_root)
            receipt_path = state_root / "host/host-probe-receipt.json"
            receipt_path.parent.mkdir(parents=True)
            receipt_path.write_text(
                json.dumps(host_probe_receipt(executable_hash, plugin_root_hash, installed_tree)), encoding="utf-8",
            )
            adapter = WorkBuddyHostAdapter(
                state_root,
                verification_key=BROKER_KEY,
                executable_path=executable,
                plugin_root=plugin_root,
                clock=lambda: NOW + timedelta(minutes=1),
            )
            executable.write_bytes(b"drifted")
            self.assertEqual(adapter.probe().reasons, ("host_executable_hash_drift",))
            executable.write_bytes(b"qualified-workbuddy-executable")
            (plugin_root / "runtime.py").write_text("drift\n", encoding="utf-8")
            self.assertEqual(adapter.probe().reasons, ("host_plugin_root_hash_drift",))


class S3HostAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.store = MatterStore(Path(self.temporary.name) / "state")
        self.store.create_matter("matter-1", "cas://profile")
        self.runtime = RuntimeFixture(self.store, now=datetime.now(UTC) + timedelta(seconds=1))
        self.run = self.runtime.start(request())
        self.node = self.store.nodes(self.run["run_id"])[0]
        self.adapter = self.runtime.adapter
        self.broker = self.runtime.broker
        self.importer = self.runtime.importer

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def prepare(self, node: dict[str, object] | None = None) -> dict[str, object]:
        selected = node or self.node
        return self.broker.prepare(self.run["run_id"], selected["node_id"], input_refs=["cas://materials"])

    def test_closed_host_probe_cannot_dispatch(self) -> None:
        adapter = WorkBuddyHostAdapter(Path(self.temporary.name) / "missing-host-state", verification_key=BROKER_KEY)
        with self.assertRaises(HostAdapterUnavailable):
            HostDispatchBroker(self.store, adapter).prepare(self.run["run_id"], self.node["node_id"], input_refs=[])
        self.assertEqual(self.store.nodes(self.run["run_id"])[0]["state"], "PENDING")

    def test_exact_role_ticket_and_successful_evidence_triangle(self) -> None:
        dispatch = self.prepare()
        self.assertEqual(dispatch["ticket"]["role_id"], "case-conductor")
        self.assertIsNone(dispatch["ticket"]["knowledge_provider_handle"])
        self.assertNotIn("runtime_identity", dispatch["ticket"])
        node_result = result(self.store, self.node)
        accepted = self.importer.accept(success_bundle(self.store, dispatch, node_result, "child-session-A"), node_result)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(self.store.nodes(self.run["run_id"])[0]["state"], "RESULT_ACCEPTED")
        receipt = accepted["receipt"]
        self.assertEqual(receipt["issued_by"], "LegalHarnessHostBroker")
        self.assertEqual(len(receipt["host_event_hashes"]), 4)

    def test_ticket_binds_latest_core_accepted_knowledge_snapshot(self) -> None:
        snapshot = {"schema_version": "1.0", "snapshot_id": "knowledge-ticket-fixture"}
        artifact_hash = self.store.cas.put_bytes(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        )["sha256"]
        self.store.record_provider_receipt(
            task_id="knowledge-ticket", matter_id="matter-1", operation="KNOWLEDGE_QUERY",
            input_hash="1" * 64, artifact_hash=artifact_hash, outcome="PASS", receipt=snapshot,
        )
        dispatch = self.prepare()
        handle = f"cas://{artifact_hash}"
        self.assertEqual(dispatch["ticket"]["knowledge_provider_handle"], handle)
        self.assertIn(handle, dispatch["ticket"]["input_refs"])
        self.assertIn(handle, dispatch["leaf_policy"]["readable_refs"])

    def test_signature_role_ticket_result_and_session_tampering_are_rejected(self) -> None:
        cases = ("signature", "role", "ticket", "result", "session", "lease")
        for index, case in enumerate(cases):
            with self.subTest(case=case):
                matter_id = f"matter-{index + 2}"
                self.store.create_matter(matter_id, "cas://profile")
                run = self.runtime.start(request(matter_id, f"task-{index + 2}"))
                node = self.store.nodes(run["run_id"])[0]
                dispatch = self.broker.prepare(run["run_id"], node["node_id"], input_refs=[])
                node_result = result(self.store, node)
                bundle = success_bundle(self.store, dispatch, node_result, f"child-{index}")
                if case == "signature":
                    bundle["events"][0]["broker_signature"] = "0" * 64
                elif case == "role":
                    event = bundle["events"][1]
                    bundle["events"][1] = signed_event(dispatch, 1, "SubagentStart", "PASS", child_session_id=f"child-{index}", role_id="wrong-agent", observed_at=datetime.fromisoformat(str(event["observed_at"])) - timedelta(seconds=1))
                elif case == "ticket":
                    bundle["events"][0]["ticket_hash"] = "0" * 64
                elif case == "result":
                    event = bundle["events"][-1]
                    bundle["events"][-1] = signed_event(dispatch, 3, "PostToolUse", "PASS", child_session_id=f"child-{index}", result_hash="0" * 64, transcript_hash=event["transcript_hash"], observed_at=datetime.fromisoformat(str(event["observed_at"])) - timedelta(seconds=3))
                else:
                    if case == "session":
                        event = bundle["events"][2]
                        bundle["events"][2] = signed_event(dispatch, 2, "SubagentStop", "PASS", child_session_id="changed", observed_at=datetime.fromisoformat(str(event["observed_at"])) - timedelta(seconds=2))
                    else:
                        bundle["capability_lease"] = "wrong-lease"
                with self.assertRaises(HostEvidenceRejected):
                    self.importer.accept(bundle, node_result)
                self.assertEqual(self.store.nodes(run["run_id"])[0]["state"], "DISPATCHED")

    def test_success_requires_one_session_and_monotonic_events_inside_dispatch_window(self) -> None:
        mutations = (
            "start_session_missing", "stop_session_missing", "post_session_missing",
            "time_invalid", "time_reverse", "time_before_dispatch", "time_after_expiry",
        )
        for index, mutation in enumerate(mutations):
            with self.subTest(mutation=mutation):
                matter_id = f"event-window-{index}"
                self.store.create_matter(matter_id, "cas://profile")
                run = self.runtime.start(request(matter_id, f"event-window-task-{index}"))
                node = self.store.nodes(run["run_id"])[0]
                dispatch = self.broker.prepare(run["run_id"], node["node_id"], input_refs=[])
                node_result = result(self.store, node)
                bundle = success_bundle(self.store, dispatch, node_result, f"window-child-{index}")
                if mutation.endswith("session_missing"):
                    event_index = {"start_session_missing": 1, "stop_session_missing": 2, "post_session_missing": 3}[mutation]
                    event = dict(bundle["events"][event_index])
                    event["child_session_id"] = None
                elif mutation == "time_invalid":
                    event_index = 2
                    event = dict(bundle["events"][event_index])
                    event["observed_at"] = "not-rfc3339"
                elif mutation == "time_reverse":
                    event_index = 2
                    event = dict(bundle["events"][event_index])
                    event["observed_at"] = bundle["events"][1]["observed_at"]
                elif mutation == "time_before_dispatch":
                    event_index = 0
                    event = dict(bundle["events"][event_index])
                    event["observed_at"] = (
                        datetime.fromisoformat(
                            self.store.host_dispatch(str(dispatch["dispatch_id"]))["created_at"],
                        ) - timedelta(seconds=1)
                    ).isoformat()
                else:
                    event_index = 3
                    event = dict(bundle["events"][event_index])
                    event["observed_at"] = (
                        datetime.fromisoformat(str(dispatch["expires_at"])) + timedelta(seconds=1)
                    ).isoformat()
                unsigned = {key: value for key, value in event.items() if key != "broker_signature"}
                event["broker_signature"] = hmac.new(BROKER_KEY, canonical(unsigned), hashlib.sha256).hexdigest()
                bundle["events"][event_index] = event
                with self.assertRaises(HostEvidenceRejected):
                    self.importer.accept(bundle, node_result)

    def test_failure_terminal_sequences_do_not_require_fake_stop(self) -> None:
        dispatch = self.prepare()
        pre_reject = {
            "schema_version": "1.0", "dispatch_id": dispatch["dispatch_id"],
            "capability_lease": dispatch["capability_lease"],
            "events": [signed_event(
                dispatch, 0, "PreToolUse", "REJECT", child_session_id=None,
                observed_at=datetime.fromisoformat(self.store.host_dispatch(str(dispatch["dispatch_id"]))["created_at"]),
            )],
        }
        rejected = self.importer.accept(pre_reject, result(self.store, self.node))
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(self.store.host_dispatch(dispatch["dispatch_id"])["state"], "REJECTED")
        self.assertEqual(self.store.nodes(self.run["run_id"])[0]["state"], "FAILED")
        self.assertEqual(self.store.run(self.run["run_id"])["status"], "STALLED_RECOVERABLE")

        sequences = (
            ((("PreToolUse", "PASS", None), ("SubagentStart", "FAIL", None)), "REJECTED"),
            ((("PreToolUse", "TIMEOUT", None),), "TIMED_OUT"),
            ((("PreToolUse", "PASS", None), ("SubagentStart", "PASS", "restart-child"), ("SessionEnd", "ERROR", "restart-child")), "REJECTED"),
            ((("PreToolUse", "PASS", None), ("SubagentStart", "PASS", "cancel-child"), ("SubagentStop", "CANCEL", "cancel-child"), ("PostToolUse", "PASS", "cancel-child")), "CANCELLED"),
        )
        for index, (steps, expected) in enumerate(sequences):
            with self.subTest(expected=expected, index=index):
                matter_id = f"terminal-{index}"
                self.store.create_matter(matter_id, "cas://profile")
                run = self.runtime.start(request(matter_id, f"terminal-task-{index}"))
                node = self.store.nodes(run["run_id"])[0]
                dispatch = self.broker.prepare(run["run_id"], node["node_id"], input_refs=[])
                opened_at = datetime.fromisoformat(self.store.host_dispatch(str(dispatch["dispatch_id"]))["created_at"])
                events = [
                    signed_event(
                        dispatch, sequence, event_type, outcome,
                        child_session_id=session, observed_at=opened_at,
                    )
                    for sequence, (event_type, outcome, session) in enumerate(steps)
                ]
                terminal = self.importer.accept(
                    {
                        "schema_version": "1.0", "dispatch_id": dispatch["dispatch_id"],
                        "capability_lease": dispatch["capability_lease"], "events": events,
                    },
                    result(self.store, node),
                )
                self.assertEqual(terminal["status"], expected)
                expected_node = "PENDING" if expected in {"CANCELLED", "TIMED_OUT"} else "FAILED"
                self.assertEqual(self.store.nodes(run["run_id"])[0]["state"], expected_node)
                self.assertEqual(
                    self.store.run(run["run_id"])["status"],
                    "RUNNING" if expected_node == "PENDING" else "STALLED_RECOVERABLE",
                )

    def test_transient_terminal_can_redispatch_and_preserves_dispatch_history(self) -> None:
        first = self.prepare()
        opened_at = datetime.fromisoformat(self.store.host_dispatch(str(first["dispatch_id"]))["created_at"])
        timeout = {
            "schema_version": "1.0", "dispatch_id": first["dispatch_id"],
            "capability_lease": first["capability_lease"],
            "events": [signed_event(
                first, 0, "PreToolUse", "TIMEOUT", child_session_id=None, observed_at=opened_at,
            )],
        }
        terminal = self.importer.accept(timeout, result(self.store, self.node))
        self.assertEqual(terminal["status"], "TIMED_OUT")
        self.assertEqual(self.store.nodes(self.run["run_id"])[0]["state"], "PENDING")

        replay = self.importer.accept(timeout, result(self.store, self.node))
        self.assertEqual(replay, terminal)

        second = self.prepare()
        accepted = self.importer.accept(
            success_bundle(self.store, second, result(self.store, self.node), "retry-child"),
            result(self.store, self.node),
        )
        self.assertTrue(accepted["accepted"])
        with contextlib.closing(self.store._connect()) as connection:  # noqa: SLF001 - state-history contract assertion
            history = connection.execute(
                "SELECT dispatch_id,state FROM host_dispatches WHERE run_id=? AND node_id=? ORDER BY created_at",
                (self.run["run_id"], self.node["node_id"]),
            ).fetchall()
        self.assertEqual([(row["dispatch_id"], row["state"]) for row in history], [
            (first["dispatch_id"], "TIMED_OUT"), (second["dispatch_id"], "ACCEPTED"),
        ])

        matter_id = "matter-retry-cap"
        self.store.create_matter(matter_id, "cas://profile")
        capped_run = self.runtime.start(request(matter_id, "task-retry-cap"))
        capped_node = self.store.nodes(capped_run["run_id"])[0]
        for attempt in range(2):
            capped_dispatch = self.broker.prepare(capped_run["run_id"], capped_node["node_id"], input_refs=[])
            capped_opened = datetime.fromisoformat(
                self.store.host_dispatch(str(capped_dispatch["dispatch_id"]))["created_at"],
            )
            self.importer.accept({
                "schema_version": "1.0", "dispatch_id": capped_dispatch["dispatch_id"],
                "capability_lease": capped_dispatch["capability_lease"],
                "events": [signed_event(
                    capped_dispatch, 0, "PreToolUse", "TIMEOUT",
                    child_session_id=None, observed_at=capped_opened,
                )],
            }, result(self.store, capped_node))
            self.assertEqual(
                self.store.nodes(capped_run["run_id"])[0]["state"],
                "PENDING" if attempt == 0 else "FAILED",
            )
        self.assertEqual(self.store.run(capped_run["run_id"])["status"], "STALLED_RECOVERABLE")

    def test_late_result_replay_and_child_session_reuse_are_rejected(self) -> None:
        dispatch = self.prepare()
        node_result = result(self.store, self.node)
        bundle = success_bundle(self.store, dispatch, node_result, "unique-child")
        self.importer.accept(bundle, node_result)
        with self.assertRaisesRegex(HostEvidenceRejected, "not_open"):
            self.importer.accept(bundle, node_result)

        second = self.runtime.start(request(task_id="task-2"))
        second_node = self.store.nodes(second["run_id"])[0]
        second_dispatch = self.broker.prepare(second["run_id"], second_node["node_id"], input_refs=[])
        with self.assertRaisesRegex(HostEvidenceRejected, "session_reuse"):
            self.importer.accept(
                success_bundle(self.store, second_dispatch, result(self.store, second_node), "unique-child"),
                result(self.store, second_node),
            )

        third_matter = "matter-late"
        self.store.create_matter(third_matter, "cas://profile")
        late_run = self.runtime.start(request(third_matter, "task-late"))
        late_node = self.store.nodes(late_run["run_id"])[0]
        late_dispatch = self.broker.prepare(late_run["run_id"], late_node["node_id"], input_refs=[])
        late_importer = HostEventImporter(
            self.store, broker_verification_key=BROKER_KEY, core_seal_key=CORE_KEY,
            clock=lambda: NOW + timedelta(minutes=31),
        )
        with self.assertRaisesRegex(HostEvidenceRejected, "late"):
            late_importer.accept(
                success_bundle(self.store, late_dispatch, result(self.store, late_node), "late-child"),
                result(self.store, late_node),
            )

    def test_sealed_evidence_resumes_after_apply_interruption_even_after_deadline(self) -> None:
        dispatch = self.prepare()
        node_result = result(self.store, self.node)
        bundle = success_bundle(self.store, dispatch, node_result, "resume-child")
        original_apply = self.store.apply_node_result_to_matter

        def interrupt_after_seal(*args: object, **kwargs: object) -> dict[str, object]:
            raise RuntimeError("simulated_process_loss_after_seal")

        self.store.apply_node_result_to_matter = interrupt_after_seal  # type: ignore[method-assign]
        with self.assertRaisesRegex(RuntimeError, "simulated_process_loss"):
            self.importer.accept(bundle, node_result)
        self.assertEqual(self.store.host_dispatch(dispatch["dispatch_id"])["state"], "EVIDENCE_READY")
        sealed_receipt = self.store.host_evidence_for_dispatch(dispatch["dispatch_id"])["receipt"]

        self.store.apply_node_result_to_matter = original_apply  # type: ignore[method-assign]
        expired_importer = HostEventImporter(
            self.store, broker_verification_key=BROKER_KEY, core_seal_key=CORE_KEY,
            clock=lambda: NOW + timedelta(hours=2),
        )
        resumed = expired_importer.accept(bundle, node_result)
        self.assertTrue(resumed["resumed"])
        self.assertEqual(resumed["receipt"], sealed_receipt)
        self.assertEqual(self.store.host_dispatch(dispatch["dispatch_id"])["state"], "ACCEPTED")


if __name__ == "__main__":
    unittest.main()
