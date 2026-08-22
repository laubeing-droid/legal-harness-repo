from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/activation"))
from activation_controller import (  # noqa: E402
    ActivationController,
    ActivationError,
    IncidentController,
    IncidentDegradedError,
    canonical,
    gate_registry,
    seal,
    sha256,
    signed_gate_report,
    signed_incident_signal,
    verify_activation_state,
)


class S10ActivationTests(unittest.TestCase):
    publisher_key = b"activation-publisher-test-key-32b"
    consumption_key = b"activation-consumption-test-key-32"
    envelope = "d" * 64
    installed_tree = "f" * 64

    @staticmethod
    def gate_owner_keys() -> dict[str, tuple[str, bytes]]:
        return {
            owner: (
                f"{owner}-test-key-v1",
                hashlib.sha256(f"s10-gate-owner:{owner}".encode()).digest(),
            )
            for owner in set(gate_registry().values())
        }

    def controller(self) -> ActivationController:
        return ActivationController(self.gate_owner_keys(), self.publisher_key, self.consumption_key)

    def reports(self, root: Path, controller: ActivationController) -> None:
        root.mkdir()
        for phase in ("PRE", "LIVE"):
            for gate_id in controller.expected_gates:
                owner = controller.expected_gate_owners[gate_id]
                key_id, key = self.gate_owner_keys()[owner]
                report = signed_gate_report(
                    gate_id, phase, self.envelope, ["e" * 64], owner, key_id, key,
                )
                (root / f"{phase}-{gate_id}.json").write_bytes(canonical(report))

    def command_and_consumption(
        self,
        controller: ActivationController,
        *,
        command_id: str = "activation-command-1",
        idempotency_key: str = "activation_idempotency_000001",
        consumption_ref: str = "activation-consumption-1",
        nonce: str = "nonce_activation_000001",
        profile_hash: str = "b" * 64,
        expired: bool = False,
        issued_offset_seconds: int = 0,
    ) -> tuple[dict[str, object], dict[str, object], str]:
        now = datetime.now(timezone.utc)
        window_starts = now - timedelta(minutes=10 if expired else 1)
        window_expires = now - timedelta(minutes=5) if expired else now + timedelta(minutes=5)
        issued_at = now - timedelta(minutes=9) if expired else now - timedelta(seconds=issued_offset_seconds)
        consumed_at = now - timedelta(minutes=8) if expired else now
        command: dict[str, object] = {
            "schema_version": "1.0", "command_id": command_id,
            "idempotency_key": idempotency_key, "cutover_id": "cutover-fixture",
            "window_id": "window-fixture-01",
            "window_starts_at": window_starts.isoformat(),
            "window_expires_at": window_expires.isoformat(),
            "release_envelope_hash": self.envelope,
            "profile_hash": profile_hash, "manual_bundle_generation": 1,
            "manual_bundle_hash": "c" * 64,
            "authorization_consumption_ref": consumption_ref,
            "authorization_consumption_hash": "0" * 64,
            "expected_installed_tree_sha256": self.installed_tree,
            "publisher": "ReleasePublisher/v1", "expected_state": "ACTIVATION_READY",
            "issued_at": issued_at.isoformat(), "publisher_signature": "0" * 64,
        }
        consumption: dict[str, object] = {
            "schema_version": "1.0", "receipt_id": consumption_ref,
            "authorization_id": f"authorization-{consumption_ref}", "authorization_hash": "a" * 64,
            "nonce": nonce, "consumed_at": consumed_at.isoformat(),
            "consumer": "ActivationAuthorizationBroker/v1",
            "operation_hash": controller.operation_hash(command), "status": "CONSUMED",
        }
        command["authorization_consumption_hash"] = sha256(canonical(consumption))
        unsigned = {key: value for key, value in command.items() if key != "publisher_signature"}
        command["publisher_signature"] = seal(unsigned, self.publisher_key)
        return command, consumption, seal(consumption, self.consumption_key)

    @staticmethod
    def host_receipt(command: dict[str, object], installed_tree: str) -> dict[str, object]:
        return {
            "schema_version": "1.0", "status": "ACTIVATED",
            "command_id": command["command_id"], "idempotency_key": command["idempotency_key"],
            "installed_tree_sha256": installed_tree, "observed_at": datetime.now(timezone.utc).isoformat(),
        }

    def test_missing_or_tampered_gate_blocks_and_all_signed_reports_are_ready(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller()
            reports = root / "reports"; reports.mkdir()
            self.assertEqual(controller.assess(reports, self.envelope)["status"], "BLOCKED")
            reports.rmdir(); self.reports(reports, controller)
            self.assertEqual(controller.assess(reports, self.envelope)["status"], "ACTIVATION_READY")
            path = reports / "PRE-G0.json"
            value = json.loads(path.read_bytes()); value["status"] = "CLOSED_BLOCK"; path.write_bytes(canonical(value))
            self.assertEqual(controller.assess(reports, self.envelope)["status"], "BLOCKED")

            keys = self.gate_owner_keys()
            owners = sorted(keys)
            reused = dict(keys); reused[owners[1]] = (reused[owners[1]][0], reused[owners[0]][1])
            with self.assertRaisesRegex(ActivationError, "independent across owners"):
                ActivationController(reused, self.publisher_key, self.consumption_key)
            with self.assertRaisesRegex(ActivationError, "authorization verification key required"):
                ActivationController(keys, self.publisher_key)
            with self.assertRaisesRegex(ActivationError, "authorization key must be independent"):
                ActivationController(keys, self.publisher_key, self.publisher_key)
            replaced = dict(keys); replaced[owners[0]], replaced[owners[1]] = replaced[owners[1]], replaced[owners[0]]
            replacement_controller = ActivationController(replaced, self.publisher_key, self.consumption_key)
            for item in reports.iterdir():
                item.unlink()
            reports.rmdir(); self.reports(reports, controller)
            self.assertEqual(replacement_controller.assess(reports, self.envelope)["status"], "BLOCKED")

    def test_signed_command_consumption_tree_binding_and_exact_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller(); reports = root / "reports"
            self.reports(reports, controller)
            command, consumption, consumption_signature = self.command_and_consumption(controller)
            ledger = root / "activation-ledger.json"
            controller.initialize_ledger(ledger, self.envelope, self.installed_tree)

            extra = dict(command); extra["unexpected"] = True
            with self.assertRaisesRegex(ActivationError, "command contract invalid"):
                controller.activate(reports, extra, consumption, consumption_signature, ledger, None)
            bad_signature = dict(command); bad_signature["publisher_signature"] = "0" * 64
            with self.assertRaisesRegex(ActivationError, "publisher-signed"):
                controller.activate(reports, bad_signature, consumption, consumption_signature, ledger, None)
            with self.assertRaisesRegex(ActivationError, "consumption receipt signature invalid"):
                controller.activate(reports, command, consumption, "0" * 64, ledger, None)
            with self.assertRaisesRegex(ActivationError, "callback required"):
                controller.activate(reports, command, consumption, consumption_signature, ledger, None)
            with self.assertRaisesRegex(ActivationError, "installed tree"):
                controller.activate(
                    reports, command, consumption, consumption_signature, ledger,
                    lambda current: self.host_receipt(current, "1" * 64),
                )

    def test_gate_report_future_stale_reversed_phase_and_post_command_times_block(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller(); reports = root / "reports"
            self.reports(reports, controller)
            owner = controller.expected_gate_owners["G0"]
            key_id, key = self.gate_owner_keys()[owner]
            now = datetime.now(timezone.utc)

            future = signed_gate_report(
                "G0", "PRE", self.envelope, ["e" * 64], owner, key_id, key,
                evaluated_at=now + timedelta(minutes=1), expires_at=now + timedelta(minutes=2),
            )
            (reports / "PRE-G0.json").write_bytes(canonical(future))
            assessment = controller.assess(reports, self.envelope)
            self.assertIn("invalid_time_window:PRE-G0", assessment["block_reasons"])

            stale = signed_gate_report(
                "G0", "PRE", self.envelope, ["e" * 64], owner, key_id, key,
                evaluated_at=now - timedelta(minutes=20), expires_at=now - timedelta(minutes=10),
            )
            (reports / "PRE-G0.json").write_bytes(canonical(stale))
            assessment = controller.assess(reports, self.envelope)
            self.assertIn("invalid_time_window:PRE-G0", assessment["block_reasons"])

            pre = signed_gate_report(
                "G0", "PRE", self.envelope, ["e" * 64], owner, key_id, key,
                evaluated_at=now - timedelta(minutes=1), expires_at=now + timedelta(minutes=5),
            )
            live = signed_gate_report(
                "G0", "LIVE", self.envelope, ["e" * 64], owner, key_id, key,
                evaluated_at=now - timedelta(minutes=2), expires_at=now + timedelta(minutes=5),
            )
            (reports / "PRE-G0.json").write_bytes(canonical(pre))
            (reports / "LIVE-G0.json").write_bytes(canonical(live))
            assessment = controller.assess(reports, self.envelope)
            self.assertIn("phase_time_reversed:G0", assessment["block_reasons"])

            for item in reports.iterdir():
                item.unlink()
            reports.rmdir(); self.reports(reports, controller)
            command, consumption, signature = self.command_and_consumption(
                controller, issued_offset_seconds=30,
            )
            ledger = root / "activation-ledger.json"
            controller.initialize_ledger(ledger, self.envelope, self.installed_tree)
            with self.assertRaisesRegex(ActivationError, "all PRE/LIVE gates must pass"):
                controller.activate(
                    reports, command, consumption, signature, ledger,
                    lambda current: self.host_receipt(current, self.installed_tree),
                )
            self.assertEqual(json.loads(ledger.read_bytes())["state"], "ACTIVATION_READY")
            self.assertEqual(json.loads(ledger.read_bytes())["receipts"], [])
            expired_command, expired_consumption, expired_signature = self.command_and_consumption(
                controller, consumption_ref="activation-consumption-expired",
                nonce="nonce_activation_expired_01", expired=True,
            )
            with self.assertRaisesRegex(ActivationError, "outside signed window"):
                controller.activate(
                    reports, expired_command, expired_consumption, expired_signature, ledger,
                    lambda current: self.host_receipt(current, self.installed_tree),
                )

    def test_idempotent_retry_returns_same_receipt_and_drift_or_replay_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller(); reports = root / "reports"
            self.reports(reports, controller)
            command, consumption, consumption_signature = self.command_and_consumption(controller)
            ledger = root / "activation-ledger.json"; callbacks = 0
            controller.initialize_ledger(ledger, self.envelope, self.installed_tree)

            def activate_host(current: dict[str, object]) -> dict[str, object]:
                nonlocal callbacks
                callbacks += 1
                return self.host_receipt(current, self.installed_tree)

            first = controller.activate(reports, command, consumption, consumption_signature, ledger, activate_host)
            second = controller.activate(reports, command, consumption, consumption_signature, ledger, activate_host)
            self.assertEqual(second, first); self.assertEqual(callbacks, 1)
            self.assertEqual(first["new_state"], "ACTIVATED_OBSERVING")
            self.assertEqual(first["installed_tree_sha256"], self.installed_tree)
            receipt_schema = json.loads((ROOT / "rules/contracts/activation-state-receipt.schema.json").read_bytes())
            self.assertEqual(set(first), set(receipt_schema["required"]))

            drift_command, drift_consumption, drift_signature = self.command_and_consumption(
                controller, profile_hash="c" * 64, consumption_ref="activation-consumption-drift",
                nonce="nonce_activation_drift_01",
            )
            with self.assertRaisesRegex(ActivationError, "idempotency drift"):
                controller.activate(reports, drift_command, drift_consumption, drift_signature, ledger, activate_host)

            replay_command, replay_consumption, replay_signature = self.command_and_consumption(
                controller, command_id="activation-command-2", idempotency_key="activation_idempotency_000002",
                consumption_ref="activation-consumption-2", nonce=consumption["nonce"],
            )
            with self.assertRaisesRegex(ActivationError, "consumption replay"):
                controller.activate(reports, replay_command, replay_consumption, replay_signature, ledger, activate_host)

            tampered_ledger = json.loads(ledger.read_bytes())
            tampered_ledger["receipts"][0]["profile_hash"] = "0" * 64
            ledger.write_bytes(canonical(tampered_ledger))
            with self.assertRaisesRegex(ActivationError, "whole-ledger signature invalid"):
                controller.activate(reports, command, consumption, consumption_signature, ledger, activate_host)

    def test_bootstrap_deletion_tamper_scope_and_cross_process_lock_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller(); reports = root / "reports"
            self.reports(reports, controller)
            ledger = root / "activation-ledger.json"
            command, consumption, signature = self.command_and_consumption(controller)
            with self.assertRaisesRegex(ActivationError, "explicit bootstrap"):
                controller.activate(
                    reports, command, consumption, signature, ledger,
                    lambda current: self.host_receipt(current, self.installed_tree),
                )
            initialized = controller.initialize_ledger(ledger, self.envelope, self.installed_tree)
            self.assertEqual(ledger.read_bytes(), canonical(initialized))
            with self.assertRaisesRegex(ActivationError, "bootstrap already exists"):
                controller.initialize_ledger(ledger, self.envelope, self.installed_tree)
            with self.assertRaisesRegex(ActivationError, "qualified host"):
                verify_activation_state(
                    ledger, self.publisher_key,
                    expected_release_envelope_hash="1" * 64,
                    expected_installed_tree_sha256=self.installed_tree,
                )

            entered = threading.Event()
            release = threading.Event()
            outcome: list[object] = []

            def host_callback(current: dict[str, object]) -> dict[str, object]:
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("test callback timeout")
                return self.host_receipt(current, self.installed_tree)

            def first_activation() -> None:
                try:
                    outcome.append(controller.activate(
                        reports, command, consumption, signature, ledger, host_callback,
                    ))
                except BaseException as error:  # captured for assertion in the main test thread
                    outcome.append(error)

            worker = threading.Thread(target=first_activation)
            worker.start()
            self.assertTrue(entered.wait(timeout=5))
            with self.assertRaisesRegex(ActivationError, "already in progress"):
                controller.activate(reports, command, consumption, signature, ledger, host_callback)
            release.set()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(outcome), 1)
            self.assertIsInstance(outcome[0], dict)
            verified = verify_activation_state(
                ledger, self.publisher_key,
                expected_release_envelope_hash=self.envelope,
                expected_installed_tree_sha256=self.installed_tree,
            )
            self.assertEqual(verified["status"], "PASS")

            ledger.unlink()
            with self.assertRaisesRegex(ActivationError, "deletion detected"):
                verify_activation_state(
                    ledger, self.publisher_key,
                    expected_release_envelope_hash=self.envelope,
                    expected_installed_tree_sha256=self.installed_tree,
                )
            with self.assertRaisesRegex(ActivationError, "bootstrap already exists"):
                controller.initialize_ledger(ledger, self.envelope, self.installed_tree)

    def test_signed_incident_only_degrades_activated_ledger_and_has_no_automatic_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); controller = self.controller(); reports = root / "reports"
            self.reports(reports, controller)
            command, consumption, signature = self.command_and_consumption(controller)
            ledger = root / "activation-ledger.json"
            controller.initialize_ledger(ledger, self.envelope, self.installed_tree)
            incident_key = b"independent-incident-authority-key-32b"
            incidents = IncidentController(incident_key, self.publisher_key)
            with self.assertRaisesRegex(ActivationError, "requires ACTIVATED_OBSERVING"):
                incidents.degrade(ledger, signed_incident_signal(
                    "incident-before-activation", self.envelope, self.installed_tree,
                    "ALL_LEGAL_TASKS", "P1", ["a" * 64], incident_key,
                ))
            controller.activate(
                reports, command, consumption, signature, ledger,
                lambda current: self.host_receipt(current, self.installed_tree),
            )

            signal = signed_incident_signal(
                "incident-1", self.envelope, self.installed_tree,
                "ALL_LEGAL_TASKS", "P1", ["a" * 64], incident_key,
            )
            signal_schema = json.loads((ROOT / "rules/contracts/incident-signal.schema.json").read_bytes())
            self.assertEqual(set(signal), set(signal_schema["required"]))
            tampered = dict(signal); tampered["capability"] = "OTHER"
            with self.assertRaisesRegex(ActivationError, "signature invalid"):
                incidents.degrade(ledger, tampered)
            wrong_tree = signed_incident_signal(
                "incident-wrong-tree", self.envelope, "1" * 64,
                "ALL_LEGAL_TASKS", "P1", ["a" * 64], incident_key,
            )
            with self.assertRaisesRegex(ActivationError, "installed tree binding mismatch"):
                incidents.degrade(ledger, wrong_tree)
            now = datetime.now(timezone.utc)
            stale = signed_incident_signal(
                "incident-stale", self.envelope, self.installed_tree,
                "ALL_LEGAL_TASKS", "P1", ["a" * 64], incident_key,
                observed_at=now - timedelta(hours=2), expires_at=now - timedelta(hours=1),
            )
            with self.assertRaisesRegex(ActivationError, "validity window"):
                incidents.degrade(ledger, stale)
            with self.assertRaisesRegex(ActivationError, "independent from publisher"):
                IncidentController(self.publisher_key, self.publisher_key)

            receipt = incidents.degrade(ledger, signal)
            self.assertEqual(receipt["new_state"], "DEGRADED")
            self.assertEqual(json.loads(ledger.read_bytes())["state"], "DEGRADED")
            incident_schema = json.loads((ROOT / "rules/contracts/incident-state-receipt.schema.json").read_bytes())
            self.assertEqual(set(receipt), set(incident_schema["required"]))
            with self.assertRaisesRegex(IncidentDegradedError, "human takeover required"):
                verify_activation_state(
                    ledger, self.publisher_key,
                    expected_release_envelope_hash=self.envelope,
                    expected_installed_tree_sha256=self.installed_tree,
                )
            with self.assertRaisesRegex(ActivationError, "requires ACTIVATED_OBSERVING"):
                incidents.degrade(ledger, signal)
            self.assertFalse(hasattr(incidents, "recover"))

            tampered_ledger = json.loads(ledger.read_bytes())
            tampered_ledger["incident_receipts"][0]["severity"] = "P2"
            ledger.write_bytes(canonical(tampered_ledger))
            with self.assertRaisesRegex(ActivationError, "whole-ledger signature invalid"):
                verify_activation_state(
                    ledger, self.publisher_key,
                    expected_release_envelope_hash=self.envelope,
                    expected_installed_tree_sha256=self.installed_tree,
                )

    def test_generated_command_and_receipt_schemas_match_runtime_fields(self) -> None:
        command_schema = json.loads((ROOT / "rules/contracts/activation-command.schema.json").read_bytes())
        receipt_schema = json.loads((ROOT / "rules/contracts/activation-state-receipt.schema.json").read_bytes())
        gate_schema = json.loads((ROOT / "rules/contracts/production-gate-report.schema.json").read_bytes())
        controller = self.controller()
        command, _, _ = self.command_and_consumption(controller)
        self.assertEqual(set(command_schema["required"]), set(command_schema["properties"]))
        self.assertEqual(set(command), set(command_schema["required"]))
        self.assertFalse(command_schema["additionalProperties"])
        self.assertEqual(set(receipt_schema["required"]), set(receipt_schema["properties"]))
        self.assertFalse(receipt_schema["additionalProperties"])
        self.assertTrue({"evaluator_owner", "evaluator_key_id"} <= set(gate_schema["required"]))
        self.assertEqual(set(gate_schema["required"]), set(gate_schema["properties"]))
        self.assertFalse(gate_schema["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
