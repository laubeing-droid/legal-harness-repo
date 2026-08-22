#!/usr/bin/env python3
"""S5 manual authority, search, observer and retired-automation tests."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from automation_retirement_guard import (  # noqa: E402
    AutomationRetirementRejected,
    verify_retired_automations,
)
from harness.manuals import ManualService, load_manual_routing  # noqa: E402
from harness.matter_store import MatterConflictError, MatterStore  # noqa: E402


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def create_workbuddy_db(path: Path, *, active: bool) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE automations(id TEXT PRIMARY KEY,name TEXT,status TEXT,next_run_at INTEGER,permission_mode TEXT,deleted_at INTEGER);
            CREATE TABLE automation_runtime_state(automation_id TEXT PRIMARY KEY,running INTEGER,running_started_at INTEGER,running_conversation_id TEXT);
            """
        )
        connection.execute(
            "INSERT INTO automations VALUES(?,?,?,?,?,?)",
            ("automation-1786538014243", "legal-harness-nightly-autofix", "ACTIVE", 1, "fullAccess", None if active else 2),
        )
        connection.execute(
            "INSERT INTO automation_runtime_state VALUES(?,?,?,?)",
            ("automation-1786538014243", 1 if active else 0, None, None),
        )
        connection.commit()
    finally:
        connection.close()


class ManualServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "rules").mkdir()
        shutil.copyfile(ROOT / "rules/manual-routing.yaml", self.root / "rules/manual-routing.yaml")
        self.state = self.root / "state"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_repository_formal_manuals_are_honestly_blocked(self) -> None:
        result = ManualService(self.state, repository_root=ROOT).readiness()
        self.assertEqual(result["status"], "CLOSED_BLOCK")
        self.assertEqual(result["reason"], "pending_user_authorship")

    def test_confirmed_manual_indexes_searches_and_reads_exact_bytes(self) -> None:
        path = self.root / "manuals/10-民事与商事/具体事项/建设工程.md"
        path.parent.mkdir(parents=True)
        raw = "# 建设工程\n\n## 价款核对\n\n核对结算依据与材料定位。\n\n## 停止条件\n\n材料缺失时停止。\n".encode("utf-8")
        path.write_bytes(raw)
        ledger = self.state / "manuals/confirmation-ledger.jsonl"
        ledger.parent.mkdir(parents=True)
        ledger.write_text(json.dumps({
            "path": "manuals/10-民事与商事/具体事项/建设工程.md", "sha256": digest(raw),
            "decision": "USER_CONFIRMED_AUTHORSHIP", "user_message_hash": "a" * 64,
            "confirmed_at": "2026-08-22T00:00:00+00:00",
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        service = ManualService(self.state, repository_root=self.root)
        ready = service.readiness()
        self.assertEqual(ready["status"], "PASS")
        result = service.search("价款核对", budget=2, business_area="civil_commercial")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["candidates"]), 1)
        read = service.read_section(result["candidates"][0])
        self.assertIn("核对结算依据", read["text"])
        changed = bytearray(raw)
        changed[-2] = ord("X")
        path.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "manual_document_hash_drift"):
            service.read_section(result["candidates"][0])

    def test_unconfirmed_machine_metadata_and_path_escape_fail_closed(self) -> None:
        path = self.root / "manuals/20-刑事/总则.md"
        path.parent.mkdir(parents=True)
        path.write_text("# 刑事总则\n", encoding="utf-8")
        service = ManualService(self.state, repository_root=self.root)
        self.assertEqual(service.readiness()["reason"], "manual_not_user_confirmed")
        with self.assertRaisesRegex(ValueError, "manual_locator_path_invalid|manual_path_escape"):
            service.read_section({
                "path": "../secret.md", "document_sha256": "a" * 64, "title": "x",
                "section_sha256": "b" * 64, "start_byte": 0, "end_byte": 1,
            })

    def test_routing_has_exact_five_business_layers_and_no_runtime_dimension(self) -> None:
        routing = load_manual_routing(ROOT)
        self.assertEqual(len(routing["layers"]["L3"]), 5)
        self.assertNotIn("agent", json.dumps(routing, ensure_ascii=False).lower())
        for path in ROOT.glob("rules/role-contracts/*.json"):
            role = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("search_manuals", role["allowed_tools"])
            self.assertIn("read_manual_section", role["allowed_tools"])


class ObserverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")
        self.event = {
            "schema_version": "1.0", "event_id": "event-1", "matter_id": "matter-1",
            "run_id": None, "event_code": "PROVIDER_BLOCK", "capability": "legal_research",
            "outcome": "CLOSED_BLOCK", "metric_name": "gap_count", "metric_value": 1,
            "observed_at": "2026-08-22T00:00:00+00:00",
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_observation_replay_export_proposal_and_user_decision_never_change_behavior(self) -> None:
        first = self.store.record_observation(self.event)
        self.assertFalse(first["replayed"])
        self.assertTrue(self.store.record_observation(self.event)["replayed"])
        changed = dict(self.event, metric_value=2)
        with self.assertRaises(MatterConflictError):
            self.store.record_observation(changed)
        exported = self.store.export_observations()
        self.assertEqual(exported["count"], 1)
        spec = importlib.util.spec_from_file_location("observer_builder", ROOT / "tools/observer/build_human_proposals.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        outbox = self.root / "state/observer/outbox/proposals.jsonl"
        built = module.build(Path(exported["path"]), outbox, ROOT)
        self.assertEqual(built["proposal_count"], 1)
        proposal = json.loads(outbox.read_text(encoding="utf-8").strip())
        imported = self.store.import_improvement_proposal(proposal)
        self.assertEqual(imported["status"], "PENDING_USER_DECISION")
        decided = self.store.decide_improvement_proposal({
            "schema_version": "1.0", "proposal_id": proposal["proposal_id"], "decision": "ACCEPT",
            "user_message_hash": "c" * 64, "decided_at": "2026-08-22T00:01:00+00:00", "redirect_note": None,
        })
        self.assertEqual(decided["status"], "ACCEPTED_FOR_ENGINEERING")
        self.assertFalse(decided["behavior_changed"])

    def test_sensitive_or_repository_target_fields_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "observation_fields_not_closed"):
            self.store.record_observation(self.event | {"client_name": "secret"})
        event_hash = self.store.record_observation(self.event)["event_hash"]
        with self.assertRaisesRegex(ValueError, "repository_target_forbidden"):
            self.store.import_improvement_proposal({
                "schema_version": "1.0", "proposal_id": "proposal-1",
                "based_on_event_hashes": [event_hash], "suggestion": "修改 rules/router.yaml 并 git commit",
                "status": "PENDING_USER_DECISION", "created_at": "2026-08-22T00:00:00+00:00",
            })


class AutomationRetirementTests(unittest.TestCase):
    def test_read_only_retirement_guard(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "workbuddy.db"
            create_workbuddy_db(database, active=False)
            receipt = verify_retired_automations(ROOT / "rules/automation-retirement-policy.json", database)
            self.assertEqual(receipt["status"], "PASS")
            database.unlink()
            create_workbuddy_db(database, active=True)
            with self.assertRaises(AutomationRetirementRejected):
                verify_retired_automations(ROOT / "rules/automation-retirement-policy.json", database)


if __name__ == "__main__":
    unittest.main()
