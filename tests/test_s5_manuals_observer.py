#!/usr/bin/env python3
"""S5 manual authority, search, observer and retired-automation tests."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from automation_retirement_guard import (  # noqa: E402
    AutomationRetirementRejected,
    verify_retired_automations,
)
from harness.manuals import ManualService, load_manual_routing  # noqa: E402
from harness.matter_store import MatterConflictError, MatterStore  # noqa: E402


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

    def test_missing_manuals_fail_closed(self) -> None:
        result = ManualService(self.state, repository_root=self.root).readiness()
        self.assertEqual(result["status"], "CLOSED_BLOCK")
        self.assertEqual(result["reason"], "manuals_missing")

    def test_repository_manual_indexes_without_ledger_and_refreshes_after_edit(self) -> None:
        path = self.root / "manuals/10-民事与商事/具体事项/建设工程.md"
        path.parent.mkdir(parents=True)
        raw = "# 建设工程\n\n## 价款核对\n\n核对结算依据与材料定位。\n\n## 停止条件\n\n材料缺失时停止。\n".encode("utf-8")
        path.write_bytes(raw)
        service = ManualService(self.state, repository_root=self.root)
        ready = service.readiness()
        self.assertEqual(ready["status"], "PASS")
        result = service.search("价款核对", budget=2, business_area="civil_commercial")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["candidates"]), 1)
        read = service.read_section(result["candidates"][0])
        self.assertIn("核对结算依据", read["text"])
        changed = raw.replace("价款核对".encode(), "结算复核".encode()).replace(
            "核对结算依据".encode(), "复核结算依据".encode(),
        )
        path.write_bytes(changed)
        os.utime(path, ns=(1_500_000_000, 1_500_000_000))  # force probe-visible mtime change
        with self.assertRaisesRegex(ValueError, "manual_document_hash_drift"):
            service.read_section(result["candidates"][0])
        refreshed = service.search("结算复核", budget=2, business_area="civil_commercial")
        self.assertIn("复核结算依据", service.read_section(refreshed["candidates"][0])["text"])
        forged = dict(refreshed["candidates"][0], title="伪造标题")
        with self.assertRaisesRegex(ValueError, "manual_locator_title_drift"):
            service.read_section(forged)

    def test_index_reused_until_identity_or_integrity_changes(self) -> None:
        path = self.root / "manuals/10-民事与商事/具体事项/买卖.md"
        path.parent.mkdir(parents=True)
        path.write_text("# 买卖\n\n## 交付核对\n\n围绕交付与验收核对材料。\n", encoding="utf-8")
        service = ManualService(self.state, repository_root=self.root)
        first = service.readiness()
        self.assertEqual(first["status"], "PASS")
        index_file = service.index_path
        built = index_file.read_bytes()
        second = service.readiness()
        self.assertEqual(second, first)
        self.assertEqual(index_file.read_bytes(), built)  # no rewrite while identity holds
        self.assertEqual(service.search("交付核对", budget=2)["status"], "PASS")
        self.assertEqual(index_file.read_bytes(), built)
        path.write_text("# 买卖\n\n## 质量核对\n\n围绕质量与检验核对材料。\n", encoding="utf-8")
        os.utime(path, ns=(1_500_000_000, 1_500_000_000))  # force probe-visible mtime change
        rebuilt = service.readiness()
        self.assertEqual(rebuilt["status"], "PASS")
        self.assertNotEqual(rebuilt["index_sha256"], first["index_sha256"])
        stored = json.loads(index_file.read_text(encoding="utf-8"))
        self.assertEqual(
            set(stored),
            {"schema_version", "routing_sha256", "identity_sha256", "algorithm",
             "documents", "index_sha256"},
        )
        tampered = dict(stored)
        tampered["documents"] = [dict(stored["documents"][0], sha256="0" * 64)]
        index_file.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        recovered = service.readiness()
        self.assertEqual(recovered["status"], "PASS")
        self.assertEqual(recovered["index_sha256"], rebuilt["index_sha256"])
        self.assertEqual(
            service.search("质量核对", budget=2)["candidates"][0]["document_sha256"],
            json.loads(index_file.read_text(encoding="utf-8"))["documents"][0]["sha256"],
        )

    def test_machine_metadata_non_utf8_and_path_escape_fail_closed(self) -> None:
        path = self.root / "manuals/20-刑事/总则.md"
        path.parent.mkdir(parents=True)
        path.write_text("# 刑事总则\n\nmethod_id: hidden\n", encoding="utf-8")
        service = ManualService(self.state, repository_root=self.root)
        with self.assertRaisesRegex(ValueError, "manual_machine_metadata_forbidden"):
            service.readiness()
        path.write_text("# 刑事总则\n\n本skill按step-4进入review。\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "manual_machine_metadata_forbidden"):
            service.readiness()
        path.write_bytes(b"# \xff\n")
        with self.assertRaisesRegex(ValueError, "manual_not_utf8"):
            service.readiness()
        with self.assertRaisesRegex(ValueError, "manual_locator_path_invalid|manual_path_escape"):
            service.read_section({
                "schema_version": "1.0", "path": "../secret.md", "document_sha256": "a" * 64, "title": "x",
                "section_sha256": "b" * 64, "start_byte": 0, "end_byte": 1,
            })

    def test_empty_placeholder_local_path_and_unrouted_manuals_fail_closed(self) -> None:
        path = self.root / "manuals/10-民事与商事/具体事项/空稿.md"
        path.parent.mkdir(parents=True)
        for body, reason in (
            ("# 空稿\n", "manual_substantive_body_missing"),
            ("# 占位\n\nTODO：以后补。\n", "manual_placeholder_forbidden"),
            ("# 占位\n\n替换{KEY}。\n", "manual_placeholder_forbidden"),
            ("# 路径\n\n读取 " + "D" + ":\\\\private\\\\case.txt。\n", "manual_local_path_forbidden"),
        ):
            path.write_text(body, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, reason):
                ManualService(self.state, repository_root=self.root).readiness()
        path.unlink()
        unrouted = self.root / "manuals/70-未路由/说明.md"
        unrouted.parent.mkdir(parents=True)
        unrouted.write_text("# 未路由\n\n这里有实质正文但目录不在业务路由。\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "manual_route_not_closed"):
            ManualService(self.state, repository_root=self.root).readiness()

    def test_each_business_route_searches_its_own_manual(self) -> None:
        cases = {
            "civil_commercial": ("10-民事与商事", "合同审查"),
            "criminal": ("20-刑事", "刑事会见"),
            "administrative_state_compensation": ("30-行政与国家赔偿", "行政案卷"),
            "commercial_arbitration_judicial_review": ("40-商事仲裁与司法审查", "仲裁审查"),
            "enforcement": ("50-执行", "执行线索"),
        }
        for area, (directory, title) in cases.items():
            path = self.root / f"manuals/{directory}/具体事项/{title}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# {title}\n\n## 办理重点\n\n围绕{title}核对事实、材料和停止条件。\n", encoding="utf-8")
        service = ManualService(self.state, repository_root=self.root)
        for area, (_directory, title) in cases.items():
            result = service.search(title, budget=2, business_area=area)
            self.assertEqual(result["status"], "PASS")
            self.assertTrue(result["candidates"])

    def test_routing_has_exact_five_business_layers_and_no_runtime_dimension(self) -> None:
        routing = load_manual_routing(ROOT)
        self.assertEqual(len(routing["layers"]["L3"]), 5)
        self.assertNotIn("confirmation", routing)
        self.assertNotIn("agent", json.dumps(routing, ensure_ascii=False).lower())
        for path in ROOT.glob("rules/role-contracts/*.json"):
            role = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("search_manuals", role["allowed_tools"])
            self.assertIn("read_manual_section", role["allowed_tools"])


class ProductionManualCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.coverage = json.loads(
            (ROOT / "docs/upgrades/20260823-manuals-direct-production-coverage.json").read_bytes()
        )
        cls.manuals = sorted((ROOT / "manuals").rglob("*.md"))

    def test_every_rewrite_source_has_disposition_and_exact_manual_hash(self) -> None:
        rows = self.coverage["coverage"]
        self.assertEqual(len(rows), 938)
        self.assertEqual(len({row["source_path"] for row in rows}), 938)
        rewrite_rows = [row for row in rows if row["outcome"] != "excluded"]
        self.assertEqual(len(rewrite_rows), 896)
        unresolved = [
            row["source_path"] for row in rewrite_rows
            if row.get("content_units_considered", 0) < 1
            and row.get("no_reusable_content_reason") != "machine_wrapper_only"
        ]
        self.assertEqual(unresolved, [], f"rewrite sources without a closed content disposition: {unresolved}")
        for relative, expected in self.coverage["manual_hashes"].items():
            actual = hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, relative)

    def test_production_manuals_are_not_one_mechanical_template(self) -> None:
        signatures = {
            tuple(line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("## "))
            for path in self.manuals
        }
        self.assertGreaterEqual(len(signatures), 8, f"only {len(signatures)} heading templates for 66 manuals")

    def test_production_manuals_do_not_repeat_stock_prose(self) -> None:
        documents_by_line: Counter[str] = Counter()
        duplicate_within: dict[str, list[str]] = {}
        for path in self.manuals:
            substantial = [
                line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                if len(line.strip()) >= 20 and not line.startswith("#")
            ]
            repeated = [line for line, count in Counter(substantial).items() if count > 1]
            if repeated:
                duplicate_within[path.relative_to(ROOT).as_posix()] = repeated
            documents_by_line.update(set(substantial))
        self.assertEqual(duplicate_within, {}, f"repeated prose inside manuals: {duplicate_within}")
        limit = len(self.manuals) // 3
        stock = {line: count for line, count in documents_by_line.items() if count > limit}
        self.assertEqual(stock, {}, f"stock prose repeated across more than {limit} manuals: {stock}")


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
