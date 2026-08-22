from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402
from harness.matter_store import MatterConflictError, MatterStore, StoreCorruptionError, _hash  # noqa: E402
from harness.providers import (  # noqa: E402
    CalculationProvider,
    KnowledgeSnapshotService,
    MaterialManifestBuilder,
    ProviderClosedBlock,
    ProviderHub,
    StatutoryDeadlineService,
)


class SyntheticExtractor:
    provider_id = "synthetic-extractor-contract-test"

    def extract(self, source: bytes, *, media_type: str, expected_pages: int | None) -> list[dict[str, object]]:
        return [
            {"page_number": 1, "text": "第一页", "extraction_method": "OCR", "ocr_confidence": 0.99},
            {"page_number": 2, "text": "低置信页", "extraction_method": "OCR", "ocr_confidence": 0.40},
        ]


class SyntheticKnowledgeProvider:
    provider_id = "synthetic-knowledge-contract-test"

    def fetch(self, query: dict[str, object]) -> dict[str, object]:
        return {
            "schema_version": "1.0", "provider_id": self.provider_id,
            "receipt": {"query": query["query"], "nonce": "contract-test"},
            "claims": [
                self._claim("claim://current", "CURRENT", "fujian", "2020-01-01", None, True, "1"),
                self._claim("claim://history", "REPEALED", "national", "2010-01-01", "2019-12-31", True, "2"),
                self._claim("claim://future", "CURRENT", "fujian", "2030-01-01", None, True, "3"),
                self._claim("claim://foreign", "CURRENT", "zhejiang", "2020-01-01", None, True, "4"),
                self._claim("claim://private", "CURRENT", "fujian", "2020-01-01", None, False, "5"),
            ],
        }

    @staticmethod
    def _claim(
        reference: str, status: str, jurisdiction: str, effective_from: str,
        effective_to: str | None, privacy_passed: bool, digit: str,
    ) -> dict[str, object]:
        return {
            "claim_ref": reference, "source_hash": digit * 64, "status": status,
            "jurisdiction": jurisdiction, "effective_from": effective_from,
            "effective_to": effective_to, "privacy_passed": privacy_passed,
        }

    def verify(self, response: dict[str, object]) -> bool:
        return response.get("receipt") == {"query": "诉讼期限", "nonce": "contract-test"}


class S4ProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_material_manifest_accounts_pages_and_marks_low_ocr_unusable(self) -> None:
        materials_root = self.root / "materials"
        materials = materials_root / "matter-1"
        materials.mkdir(parents=True)
        (materials / "note.txt").write_text("确定文本", encoding="utf-8")
        (materials / "scan.pdf").write_bytes(b"%PDF-synthetic")
        manifest = MaterialManifestBuilder(
            self.store, SyntheticExtractor(), material_root=materials_root,
        ).build("matter-1", {
            "schema_version": "1.0",
            "sources": [
                {"source_path": "note.txt", "media_type": "text/plain", "expected_pages": 1},
                {"source_path": "scan.pdf", "media_type": "application/pdf", "expected_pages": 2},
            ],
        })
        self.assertEqual((manifest["expected_count"], manifest["accounted_count"]), (3, 3))
        self.assertEqual((manifest["usable_count"], manifest["unusable_count"]), (2, 1))
        self.assertFalse(manifest["coverage_complete"])
        self.assertIn("ocr_confidence_below_0_85", manifest["open_gaps"])
        self.assertEqual(manifest["manifest_hash"], _hash({
            key: value for key, value in manifest.items() if key != "manifest_hash"
        }))

    def test_material_root_is_host_bound_and_manifest_is_matter_bound(self) -> None:
        materials_root = self.root / "materials"
        matter_a = materials_root / "matter-A"
        matter_a.mkdir(parents=True)
        (matter_a / "private.txt").write_text("CLIENT-SECRET-123", encoding="utf-8")
        service = ApplicationService(self.root / "state-bound", material_root=materials_root)

        caller_root = self.root / "caller-selected"
        caller_root.mkdir()
        (caller_root / "private.txt").write_text("WRONG-ROOT", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "material_input_fields_not_closed"):
            service.providers.execute(
                task_id="ingest-caller-root", matter_id="matter-A", operation="MATERIAL_INGEST",
                input_value={
                    "schema_version": "1.0", "allowed_root": str(caller_root),
                    "sources": [{"source_path": "private.txt", "media_type": "text/plain", "expected_pages": 1}],
                },
            )
        with self.assertRaises(KeyError):
            service.store.provider_receipt("ingest-caller-root")

        material = service.providers.execute(
            task_id="ingest-A", matter_id="matter-A", operation="MATERIAL_INGEST",
            input_value={
                "schema_version": "1.0",
                "sources": [{"source_path": "private.txt", "media_type": "text/plain", "expected_pages": 1}],
            },
        )
        legal_request = {
            "schema_version": "1.0", "task_id": "legal-B", "matter_id": "matter-B", "task_type": "legal",
            "work_mode": "FULL_CASE", "output_type": "fact_inventory", "interaction_mode": "GUIDED",
            "objective": "inventory", "matter_profile_ref": "cas://profile",
            "materials_manifest_ref": material["artifact_ref"], "target_scope": None, "base_artifact_ref": None,
            "resume_run_id": None, "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
            "tool_operation": None, "tool_input_ref": None,
        }
        with self.assertRaisesRegex(ValueError, "materials_manifest_matter_mismatch"):
            service.start(legal_request)
        with self.assertRaises(KeyError):
            service.store.matter("matter-B")

    def test_material_boundary_rejects_escape_media_spoof_and_malicious_extractor_pages(self) -> None:
        materials_root = self.root / "materials"
        materials = materials_root / "matter-1"
        materials.mkdir(parents=True)
        outside = self.root / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        builder = MaterialManifestBuilder(
            self.store, SyntheticExtractor(), material_root=materials_root,
        )
        with self.assertRaisesRegex(ValueError, "outside_allowed_root"):
            builder.build("matter-1", {
                "schema_version": "1.0",
                "sources": [{"source_path": str(outside), "media_type": "text/plain", "expected_pages": 1}],
            })
        (materials / "fake.pdf").write_bytes(b"fake")
        with self.assertRaisesRegex(ValueError, "media_type_extension_mismatch"):
            builder.build("matter-1", {
                "schema_version": "1.0",
                "sources": [{"source_path": "fake.pdf", "media_type": "text/plain", "expected_pages": 1}],
            })
        with self.assertRaisesRegex(ValueError, "outside_expected_range"):
            builder.build("matter-1", {
                "schema_version": "1.0",
                "sources": [{"source_path": "fake.pdf", "media_type": "application/pdf", "expected_pages": 1}],
            })

    def test_unavailable_ocr_is_accounted_as_gap_not_silently_dropped(self) -> None:
        materials_root = self.root / "materials"
        materials = materials_root / "matter-1"
        materials.mkdir(parents=True)
        (materials / "scan.pdf").write_bytes(b"%PDF-synthetic")
        manifest = MaterialManifestBuilder(self.store, material_root=materials_root).build("matter-1", {
            "schema_version": "1.0",
            "sources": [{"source_path": "scan.pdf", "media_type": "application/pdf", "expected_pages": 2}],
        })
        self.assertEqual((manifest["expected_count"], manifest["accounted_count"], manifest["usable_count"]), (2, 2, 0))
        self.assertIn("ocr_or_binary_parser_unavailable", manifest["open_gaps"])
        self.assertIn("extraction_provider_unavailable", manifest["open_gaps"])

    def test_knowledge_snapshot_separates_current_history_region_and_privacy(self) -> None:
        snapshot = KnowledgeSnapshotService(SyntheticKnowledgeProvider()).snapshot({
            "schema_version": "1.0", "query": "诉讼期限", "as_of": "2026-08-22T12:00:00+08:00",
            "jurisdiction": "fujian", "include_historical": True,
        })
        self.assertEqual(snapshot["current_claim_refs"], ["claim://current"])
        self.assertEqual(snapshot["historical_claim_refs"], ["claim://history"])
        self.assertTrue(any("future:not_usable_as_of" in gap for gap in snapshot["open_gaps"]))
        self.assertTrue(any("foreign:jurisdiction_not_allowed" in gap for gap in snapshot["open_gaps"]))
        self.assertTrue(any("private:privacy_not_passed" in gap for gap in snapshot["open_gaps"]))

    def test_unavailable_or_unverified_knowledge_provider_fails_closed(self) -> None:
        with self.assertRaisesRegex(ProviderClosedBlock, "external_knowledge_provider_unavailable"):
            KnowledgeSnapshotService().snapshot({
                "schema_version": "1.0", "query": "x", "as_of": "2026-08-22T00:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": False,
            })
        provider = SyntheticKnowledgeProvider()
        provider.verify = lambda response: False  # type: ignore[method-assign]
        with self.assertRaisesRegex(ProviderClosedBlock, "unverified"):
            KnowledgeSnapshotService(provider).snapshot({
                "schema_version": "1.0", "query": "诉讼期限", "as_of": "2026-08-22T00:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": False,
            })

    def test_calculation_uses_decimal_fen_rounding_and_rejects_ambiguous_inputs(self) -> None:
        provider = CalculationProvider()
        summed = provider.calculate({
            "schema_version": "1.0", "formula": "SUM_MINOR_UNITS", "inputs": ["0.10", "0.20"],
            "currency": "CNY", "source_refs": ["claim://amount"],
        })
        self.assertEqual(summed["amount_minor_units"], 30)
        interest = provider.calculate({
            "schema_version": "1.0", "formula": "SIMPLE_INTEREST_DAILY",
            "inputs": ["principal=1000.00", "annual_rate=0.05", "days=30", "year_basis=365"],
            "currency": "CNY", "source_refs": ["claim://principal", "claim://rate"],
        })
        self.assertEqual(interest["amount_minor_units"], 411)
        for invalid_inputs in (["0.001"], [0.10], ["NaN"]):
            with self.subTest(invalid_inputs=invalid_inputs), self.assertRaises(ValueError):
                provider.calculate({
                    "schema_version": "1.0", "formula": "SUM_MINOR_UNITS", "inputs": invalid_inputs,
                    "currency": "CNY", "source_refs": ["claim://amount"],
                })

    def test_deadline_requires_current_claim_and_blocks_missing_business_calendar(self) -> None:
        hub = ProviderHub(self.store, knowledge_provider=SyntheticKnowledgeProvider())
        knowledge = hub.execute(
            task_id="knowledge-1", matter_id="matter-1", operation="KNOWLEDGE_QUERY",
            input_value={
                "schema_version": "1.0", "query": "诉讼期限", "as_of": "2026-08-22T12:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": True,
            },
        )
        base = {
            "schema_version": "1.0", "rule_claim_ref": "claim://current",
            "knowledge_snapshot_ref": knowledge["artifact_ref"], "trigger_event_ref": "event://served",
            "trigger_at": "2026-08-22T10:00:00+08:00", "timezone": "Asia/Shanghai",
            "counting_mode": "CALENDAR_DAYS", "duration_days": 15, "start_offset_days": 1,
        }
        receipt = StatutoryDeadlineService(self.store).calculate(base)
        self.assertTrue(receipt["starts_at"].startswith("2026-08-23T00:00:00"))
        self.assertTrue(receipt["expires_at"].startswith("2026-09-06T23:59:59"))
        with self.assertRaisesRegex(ProviderClosedBlock, "not_current"):
            StatutoryDeadlineService(self.store).calculate(base | {"rule_claim_ref": "claim://history"})
        with self.assertRaisesRegex(ProviderClosedBlock, "holiday_calendar"):
            StatutoryDeadlineService(self.store).calculate(base | {"counting_mode": "BUSINESS_DAYS"})
        with self.assertRaisesRegex(ValueError, "timezone_invalid"):
            StatutoryDeadlineService(self.store).calculate(base | {"timezone": "Mars/Olympus"})
        fake_without_hash = {
            key: value for key, value in knowledge["receipt"].items() if key != "snapshot_hash"
        }
        fake_without_hash["snapshot_id"] = "self-signed-fake"
        fake = fake_without_hash | {"snapshot_hash": _hash(fake_without_hash)}
        fake_hash = self.store.cas.put_bytes(json.dumps(fake, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))["sha256"]
        with self.assertRaisesRegex(ProviderClosedBlock, "not_accepted_by_core"):
            StatutoryDeadlineService(self.store).calculate(base | {"knowledge_snapshot_ref": f"cas://{fake_hash}"})

    def test_legal_request_only_consumes_complete_core_accepted_material_manifest(self) -> None:
        materials_root = self.root / "legal-materials"
        materials = materials_root / "legal-matter"
        materials.mkdir(parents=True)
        (materials / "record.txt").write_text("完整材料", encoding="utf-8")
        service = ApplicationService(self.root / "legal-state", material_root=materials_root)
        material_input = {
            "schema_version": "1.0",
            "sources": [{"source_path": "record.txt", "media_type": "text/plain", "expected_pages": 1}],
        }
        material = service.providers.execute(
            task_id="material-tool", matter_id="legal-matter", operation="MATERIAL_INGEST", input_value=material_input,
        )
        legal_request = {
            "schema_version": "1.0", "task_id": "legal-1", "matter_id": "legal-matter", "task_type": "legal",
            "work_mode": "FULL_CASE", "output_type": "fact_inventory", "interaction_mode": "GUIDED",
            "objective": "inventory", "matter_profile_ref": "cas://profile",
            "materials_manifest_ref": material["artifact_ref"], "target_scope": None, "base_artifact_ref": None,
            "resume_run_id": None, "parent_output_contract_ref": None, "document_contract_ref": None,
            "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
            "tool_operation": None, "tool_input_ref": None,
        }
        proposal = service.start(legal_request)
        self.assertEqual(proposal["status"], "NEEDS_TASK_DECISION")
        self.assertEqual(proposal["reason"], "initial_task_plan_confirmation_required")
        fake_hash = service.store.cas.put_bytes(b"{}")["sha256"]
        with self.assertRaisesRegex(ValueError, "not_accepted_by_core"):
            service.start(legal_request | {"task_id": "legal-2", "materials_manifest_ref": f"cas://{fake_hash}"})

    def test_public_tool_entry_is_idempotent_and_external_knowledge_stays_closed(self) -> None:
        service = ApplicationService(self.root / "public-state")
        input_value = {
            "schema_version": "1.0", "query": "现行法", "as_of": "2026-08-22T00:00:00+08:00",
            "jurisdiction": "fujian", "include_historical": False,
        }
        input_hash = service.store.cas.put_bytes(json.dumps(input_value).encode("utf-8"))["sha256"]
        request = {
            "schema_version": "1.0", "task_id": "tool-1", "matter_id": "matter-1", "task_type": "tool",
            "work_mode": "FAST_DELIVERY", "output_type": "tool_artifact", "interaction_mode": "GUIDED",
            "objective": "query", "matter_profile_ref": None, "materials_manifest_ref": None,
            "target_scope": None, "base_artifact_ref": None, "resume_run_id": None,
            "parent_output_contract_ref": None, "document_contract_ref": None, "benchmark_execution_ref": None,
            "deadline_at": None, "delivery_reserve_minutes": None, "tool_operation": "KNOWLEDGE_QUERY",
            "tool_input_ref": f"cas://{input_hash}",
        }
        first = service.start(request)
        second = service.start(request)
        self.assertEqual(first["status"], "CLOSED_BLOCK")
        self.assertEqual(first["receipt"]["reason"], "external_knowledge_provider_unavailable")
        self.assertTrue(second["idempotent"])
        with self.assertRaisesRegex(MatterConflictError, "provider_task_id_conflict"):
            changed_hash = service.store.cas.put_bytes(json.dumps(input_value | {"query": "changed"}).encode("utf-8"))["sha256"]
            service.start(request | {"tool_input_ref": f"cas://{changed_hash}"})

    def test_store_v1_migrates_forward_and_unknown_version_is_not_mutated(self) -> None:
        migration_root = self.root / "migration-state"
        initial = MatterStore(migration_root)
        with contextlib.closing(sqlite3.connect(initial.database_path)) as connection:
            connection.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
            connection.commit()
        migrated = MatterStore(migration_root)
        with contextlib.closing(sqlite3.connect(migrated.database_path)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone(), ("5",))
            self.assertIsNotNone(connection.execute("SELECT name FROM sqlite_master WHERE name='provider_receipts'").fetchone())
            self.assertIsNotNone(connection.execute("SELECT name FROM sqlite_master WHERE name='observation_events'").fetchone())
            self.assertIsNotNone(connection.execute("SELECT name FROM sqlite_master WHERE name='task_plans'").fetchone())
            self.assertIsNotNone(connection.execute("SELECT name FROM sqlite_master WHERE name='task_plan_decisions'").fetchone())
            self.assertIsNotNone(connection.execute("SELECT name FROM sqlite_master WHERE name='graph_revisions'").fetchone())

        corrupt_root = self.root / "corrupt-version"
        corrupt_core = corrupt_root / "core"
        corrupt_core.mkdir(parents=True)
        database = corrupt_core / "matter-store.sqlite3"
        with contextlib.closing(sqlite3.connect(database)) as connection:
            connection.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) STRICT")
            connection.execute("INSERT INTO metadata VALUES('schema_version','999')")
            connection.execute("CREATE TABLE marker(value TEXT) STRICT")
            connection.commit()
        with self.assertRaises(StoreCorruptionError):
            MatterStore(corrupt_root)
        with contextlib.closing(sqlite3.connect(database)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables, {"metadata", "marker"})


if __name__ == "__main__":
    unittest.main()
