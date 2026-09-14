from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import hmac
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402
from harness.matter_store import MatterConflictError, MatterStore, StoreCorruptionError, _canonical, _hash  # noqa: E402
from harness.public_entry import service as public_service  # noqa: E402
from tests.helpers.retirement_fixture import workbuddy_guard_env  # noqa: E402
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
    provider_version = "synthetic-v1"
    holiday_calendar_version = "synthetic-calendar-v1"

    def fetch(self, query: dict[str, object]) -> dict[str, object]:
        return {
            "schema_version": "1.0", "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "holiday_calendar_version": self.holiday_calendar_version,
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
            "deadline_rule": ({
                "rule_claim_ref": reference, "rule_version": "deadline-synthetic-v1",
                "jurisdiction": jurisdiction, "effective_from": effective_from,
                "effective_to": effective_to, "duration_days": 15,
                "counting_mode": "CALENDAR_DAYS", "start_offset_days": 1,
                "boundary_inclusive": True, "timezone": "Asia/Shanghai",
                "holiday_calendar_required": False, "duration_unit": "days",
                "event_time_field": "served_at",
                "authority_source_refs": [f"cas://{digit * 64}"],
            } if reference == "claim://current" else None),
        }

    def verify(self, response: dict[str, object]) -> bool:
        return response.get("receipt") == {"query": "诉讼期限", "nonce": "contract-test"}


class SyntheticHolidayCalendar:
    provider_id = "synthetic-holiday-calendar"
    holiday_calendar_version = "synthetic-calendar-v1"

    def is_business_day(self, value: object) -> bool:
        day = value.date()  # type: ignore[attr-defined]
        return day.weekday() < 5 and day.isoformat() != "2026-08-31"


class S4ProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def bind_procedural_event(
        self, matter_id: str, *, served_at: str = "2026-08-22T10:00:00+08:00",
        event_fields: dict | None = None,
    ) -> str:
        event = {
            "schema_version": "1.0", "event_id": f"served-{matter_id}",
            "event_type": "SERVICE", "occurred_at": served_at, "served_at": served_at,
            "source_refs": ["cas://" + "a" * 64], "open_gaps": [],
        }
        event.update(event_fields or {})
        event_ref = f"cas://{self.store.cas.put_bytes(_canonical(event))['sha256']}"
        profile = {
            "schema_version": "1.0", "matter_id": matter_id, "title": "synthetic matter",
            "client_objectives": ["synthetic test"], "party_refs": [],
            "representation_profile_ref": None, "procedural_context_ref": None,
            "procedural_event_refs": [event_ref], "open_gaps": [],
        }
        profile_ref = f"cas://{self.store.cas.put_bytes(_canonical(profile))['sha256']}"
        self.store.create_matter(matter_id, profile_ref)
        return event_ref

    def test_material_manifest_accounts_pages_and_flags_low_ocr_hint(self) -> None:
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
        # Low OCR confidence is a review hint, not a usability gate (§11.1).
        self.assertEqual((manifest["usable_count"], manifest["unusable_count"]), (3, 0))
        self.assertFalse(manifest["coverage_complete"])
        self.assertIn("ocr_low_confidence_hint", manifest["open_gaps"])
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
            service.store.provider_receipt("matter-A", "ingest-caller-root")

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

    def test_unreadable_pdf_is_accounted_as_gap_not_silently_dropped(self) -> None:
        materials_root = self.root / "materials"
        materials = materials_root / "matter-1"
        materials.mkdir(parents=True)
        (materials / "scan.pdf").write_bytes(b"%PDF-synthetic")
        manifest = MaterialManifestBuilder(self.store, material_root=materials_root).build("matter-1", {
            "schema_version": "1.0",
            "sources": [{"source_path": "scan.pdf", "media_type": "application/pdf", "expected_pages": 2}],
        })
        self.assertEqual((manifest["expected_count"], manifest["accounted_count"], manifest["usable_count"]), (2, 2, 0))
        self.assertTrue(any(gap.startswith("pdf_unreadable") for gap in manifest["open_gaps"]))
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
        event_ref = self.bind_procedural_event("matter-1")
        knowledge = hub.execute(
            task_id="knowledge-1", matter_id="matter-1", operation="KNOWLEDGE_QUERY",
            input_value={
                "schema_version": "1.0", "query": "诉讼期限", "as_of": "2026-08-22T12:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": True,
            },
        )
        base = {
            "schema_version": "1.0", "rule_claim_ref": "claim://current",
            "knowledge_snapshot_ref": knowledge["artifact_ref"], "trigger_event_ref": event_ref,
        }
        receipt = hub.execute(
            task_id="deadline-1", matter_id="matter-1",
            operation="CALCULATE_STATUTORY_DEADLINE", input_value=base,
        )["receipt"]
        self.assertTrue(receipt["starts_at"].startswith("2026-08-23T00:00:00"))
        self.assertTrue(receipt["expires_at"].startswith("2026-09-06T23:59:59"))
        self.assertEqual(receipt["rule_version"], "deadline-synthetic-v1")
        self.assertEqual(receipt["event_time_field"], "served_at")
        for injected in (
            {"duration_days": 99}, {"start_offset_days": 0}, {"counting_mode": "BUSINESS_DAYS"},
            {"timezone": "Mars/Olympus"}, {"trigger_at": "2030-01-01T00:00:00+08:00"},
        ):
            with self.subTest(injected=injected), self.assertRaisesRegex(ValueError, "fields_not_closed"):
                hub.deadlines.calculate(base | injected, matter_id="matter-1")
        with self.assertRaisesRegex(ProviderClosedBlock, "not_current"):
            hub.deadlines.calculate(base | {"rule_claim_ref": "claim://history"}, matter_id="matter-1")
        fake_without_hash = {
            key: value for key, value in knowledge["receipt"].items() if key != "snapshot_hash"
        }
        fake_without_hash["snapshot_id"] = "self-signed-fake"
        fake = fake_without_hash | {"snapshot_hash": _hash(fake_without_hash)}
        fake_hash = self.store.cas.put_bytes(json.dumps(fake, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))["sha256"]
        with self.assertRaisesRegex(ProviderClosedBlock, "not_accepted_by_core"):
            hub.deadlines.calculate(
                base | {"knowledge_snapshot_ref": f"cas://{fake_hash}"}, matter_id="matter-1",
            )

        other_event = self.bind_procedural_event("matter-2")
        with self.assertRaisesRegex(ProviderClosedBlock, "event_matter_mismatch"):
            hub.deadlines.calculate(base | {"trigger_event_ref": other_event}, matter_id="matter-1")

    def test_deadline_replays_leap_boundary_and_signed_calendar_rules(self) -> None:
        cases = (
            ("leap", "2028-02-28T10:00:00+08:00", {
                "duration_days": 3, "start_offset_days": 0, "boundary_inclusive": True,
            }, "2028-03-01T23:59:59"),
            ("exclusive", "2026-01-31T10:00:00+08:00", {
                "duration_days": 1, "start_offset_days": 0, "boundary_inclusive": False,
            }, "2026-02-01T23:59:59"),
            ("business", "2026-08-28T10:00:00+08:00", {
                "duration_days": 1, "start_offset_days": 1, "boundary_inclusive": True,
                "counting_mode": "BUSINESS_DAYS", "holiday_calendar_required": True,
            }, "2026-09-01T23:59:59"),
        )
        for name, served_at, changes, expected in cases:
            with self.subTest(case=name):
                provider = SyntheticKnowledgeProvider()
                original_fetch = provider.fetch

                def fetch(query: dict[str, object]) -> dict[str, object]:
                    response = original_fetch(query)
                    response["claims"][0]["deadline_rule"].update(changes)  # type: ignore[index,union-attr]
                    return response

                provider.fetch = fetch  # type: ignore[method-assign]
                hub = ProviderHub(
                    self.store, knowledge_provider=provider,
                    holiday_calendar=SyntheticHolidayCalendar(),
                )
                matter_id = f"deadline-{name}"
                event_ref = self.bind_procedural_event(matter_id, served_at=served_at)
                snapshot = hub.execute(
                    task_id=f"knowledge-{name}", matter_id=matter_id, operation="KNOWLEDGE_QUERY",
                    input_value={
                        "schema_version": "1.0", "query": "诉讼期限",
                        "as_of": "2026-08-22T12:00:00+08:00", "jurisdiction": "fujian",
                        "include_historical": False,
                    },
                )
                result = hub.execute(
                    task_id=f"deadline-{name}", matter_id=matter_id,
                    operation="CALCULATE_STATUTORY_DEADLINE", input_value={
                        "schema_version": "1.0", "rule_claim_ref": "claim://current",
                        "knowledge_snapshot_ref": snapshot["artifact_ref"],
                        "trigger_event_ref": event_ref,
                    },
                )
                self.assertEqual(result["status"], "PASS", result)
                self.assertTrue(result["receipt"]["expires_at"].startswith(expected))

    def test_public_entry_reads_signed_local_snapshot_without_network(self) -> None:
        snapshot_root = self.root / "knowledge"
        snapshot_root.mkdir()
        key_path = self.root / "knowledge.verify.key"
        key = b"local-snapshot-test-key-material-32"
        key_path.write_bytes(key)
        provider = SyntheticKnowledgeProvider()
        # SPLIT-LOCAL-3: the snapshot signature is optional; the public entry
        # wires no verify key, and an optional key still verifies when set.
        response = provider.fetch({"query": "诉讼期限"})
        unsigned = {
            "schema_version": "1.0", "provider_id": "local-signed-snapshot",
            "provider_version": provider.provider_version,
            "generated_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "jurisdiction": "fujian",
            "holiday_calendar": {
                "version": provider.holiday_calendar_version, "timezone": "Asia/Shanghai",
                "valid_from": "2026-01-01", "valid_to": "2026-12-31",
                "holiday_dates": [], "working_weekend_dates": [],
            },
            "claims": response["claims"],
        }
        bundle = unsigned | {
            "signature": hmac.new(key, _canonical(unsigned), hashlib.sha256).hexdigest(),
        }
        (snapshot_root / "snapshot.json").write_bytes(_canonical(bundle))
        state = self.root / "public-local-state"
        guard_env = workbuddy_guard_env(None, self.root / "guard")
        with patch.dict(os.environ, {
            "LH_LEGAL_STATE_ROOT": str(state),
            "LH_KNOWLEDGE_PROVIDER_ROOT": str(snapshot_root),
            **guard_env,
        }, clear=False):
            application = public_service()
            query = {
                "schema_version": "1.0", "query": "诉讼期限",
                "as_of": "2026-08-22T00:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": False,
            }
            input_ref = f"cas://{application.store.cas.put_bytes(_canonical(query))['sha256']}"
            result = application.start({
                "schema_version": "1.0", "task_id": "local-query", "matter_id": "matter-local",
                "task_type": "tool", "work_mode": "FAST_DELIVERY", "output_type": "tool_artifact",
                "interaction_mode": "GUIDED", "objective": "local query", "matter_profile_ref": None,
                "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
                "resume_run_id": None, "parent_output_contract_ref": None,
                "document_contract_ref": None, "benchmark_execution_ref": None,
                "deadline_at": None, "delivery_reserve_minutes": None,
                "tool_operation": "KNOWLEDGE_QUERY", "tool_input_ref": input_ref,
            })
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["provider_runtime"], {
            "mode": "LOCAL_SIGNED_SNAPSHOT", "mock": False, "external_service": False,
        })
        # With a verify key configured, a tampered signature still fails closed
        # at the provider itself (signature optional, never forgeable).
        bundle["signature"] = "0" * 64
        (snapshot_root / "snapshot.json").write_bytes(_canonical(bundle))
        from harness.providers import LocalSignedSnapshotProvider, ProviderClosedBlock

        verified_provider = LocalSignedSnapshotProvider(snapshot_root, verify_key_path=key_path)
        with self.assertRaisesRegex(ProviderClosedBlock, "knowledge_snapshot_signature_invalid"):
            verified_provider.fetch(query)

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

    def test_store_legacy_and_unknown_versions_are_rejected_without_mutation(self) -> None:
        migration_root = self.root / "migration-state"
        initial = MatterStore(migration_root)
        with contextlib.closing(sqlite3.connect(initial.database_path)) as connection:
            connection.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
            connection.commit()
        with self.assertRaisesRegex(StoreCorruptionError, "matter_store_schema_unsupported"):
            MatterStore(migration_root)
        with contextlib.closing(sqlite3.connect(initial.database_path)) as connection:
            # rejection must not mutate the frozen legacy state
            self.assertEqual(
                connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone(),
                ("1",),
            )

        corrupt_root = self.root / "corrupt-version"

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

    def test_store_legacy_and_unknown_versions_are_rejected_without_mutation(self) -> None:
        legacy_root = self.root / "legacy-state"
        initial = MatterStore(legacy_root)
        with contextlib.closing(sqlite3.connect(initial.database_path)) as connection:
            connection.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
            connection.commit()
        with self.assertRaisesRegex(StoreCorruptionError, "matter_store_schema_unsupported"):
            MatterStore(legacy_root)
        with contextlib.closing(sqlite3.connect(initial.database_path)) as connection:
            # rejection must not mutate the frozen legacy state
            self.assertEqual(
                connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone(),
                ("1",),
            )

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


class CrossCaseIdempotencyTests(unittest.TestCase):
    """SPLIT-LOCAL-3 §9.3 / H4: provider receipts never cross matters."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.materials_root = self.root / "materials"
        (self.materials_root / "matter-A").mkdir(parents=True)
        (self.materials_root / "matter-B").mkdir(parents=True)
        (self.materials_root / "matter-A/shared.txt").write_text("材料A内容", encoding="utf-8")
        (self.materials_root / "matter-B/shared.txt").write_text("材料B内容", encoding="utf-8")
        self.service = ApplicationService(
            self.root / "state", material_root=self.materials_root,
            knowledge_provider=SyntheticKnowledgeProvider(),
        )
        self.service.store.create_matter("matter-A", "cas://" + "a" * 64)
        self.service.store.create_matter("matter-B", "cas://" + "b" * 64)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _ingest(self, matter_id: str, task_id: str):
        return self.service.providers.execute(
            task_id=task_id, matter_id=matter_id, operation="MATERIAL_INGEST",
            input_value={
                "schema_version": "1.0",
                "sources": [
                    {"source_path": "shared.txt", "media_type": "text/plain", "expected_pages": 1},
                ],
            },
        )

    def test_same_task_id_in_two_matters_is_independent(self) -> None:
        first = self._ingest("matter-A", "same-task")
        second = self._ingest("matter-B", "same-task")
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(second["status"], "PASS")
        self.assertNotEqual(first["artifact_ref"], second["artifact_ref"])
        receipt_a = self.service.store.provider_receipt("matter-A", "same-task")
        receipt_b = self.service.store.provider_receipt("matter-B", "same-task")
        self.assertNotEqual(receipt_a["artifact_hash"], receipt_b["artifact_hash"])
        # Replaying in the same matter stays idempotent.
        replay = self._ingest("matter-A", "same-task")
        self.assertTrue(replay["idempotent"])
        self.assertEqual(replay["artifact_ref"], first["artifact_ref"])

    def test_conflicting_input_same_matter_same_task_is_rejected(self) -> None:
        self._ingest("matter-A", "clash")
        with self.assertRaises(MatterConflictError):
            # Same task id, different input shape: rejected as a conflict
            # (identical input would legitimately replay idempotently).
            self.service.providers.execute(
                task_id="clash", matter_id="matter-A", operation="MATERIAL_INGEST",
                input_value={
                    "schema_version": "1.0",
                    "sources": [
                        {"source_path": "shared.txt", "media_type": "text/markdown", "expected_pages": 1},
                    ],
                },
            )


class RealExtractionTests(unittest.TestCase):
    """SPLIT-LOCAL-3 §11.1: the production default parses real files."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")
        self.materials_root = self.root / "materials"
        (self.materials_root / "matter-1").mkdir(parents=True)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def _pdf_bytes(lines: list[str]) -> bytes:
        import fitz

        document = fitz.open()
        page = document.new_page()
        page.insert_text((72, 72), "\n".join(lines), fontname="china-s")
        data = document.tobytes()
        document.close()
        return data

    @unittest.skipUnless(
        importlib.util.find_spec("fitz") is not None,
        "PyMuPDF not installed (not in requirements.lock); exercised on machines that ship it",
    )
    def test_real_pdf_and_docx_are_parsed_by_default_builder(self) -> None:
        (self.materials_root / "matter-1/evidence.pdf").write_bytes(
            self._pdf_bytes(["Loan principal CNY 200,000", "Monthly rate 1.5 percent"]),
        )
        from docx import Document

        document = Document()
        document.add_paragraph("合同约定交付日期为2026年3月1日")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "期数"
        table.cell(0, 1).text = "金额"
        table.cell(1, 0).text = "第一期"
        table.cell(1, 1).text = "100,000元"
        document.save(str(self.materials_root / "matter-1/contract.docx"))
        manifest = MaterialManifestBuilder(self.store, material_root=self.materials_root).build("matter-1", {
            "schema_version": "1.0",
            "sources": [
                {"source_path": "evidence.pdf", "media_type": "application/pdf", "expected_pages": 1},
                {
                    "source_path": "contract.docx",
                    "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "expected_pages": None,
                },
            ],
        })
        self.assertEqual(manifest["usable_count"], 2)
        texts = [
            self.store.cas.read_bytes(segment["text_hash"]).decode("utf-8")
            for segment in manifest["segments"]
        ]
        joined = "\n".join(texts)
        compact = joined.replace(" ", "")
        # fitz writes per-glyph; pypdf extracts with inter-glyph spaces —
        # compare compacted for the PDF line, exact for the docx lines.
        self.assertIn("LoanprincipalCNY200,000", compact)
        self.assertIn("合同约定交付日期", joined)
        self.assertIn("100,000元", joined)

    def test_image_without_ocr_engine_is_an_honest_gap(self) -> None:
        (self.materials_root / "matter-1/scan.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        manifest = MaterialManifestBuilder(self.store, material_root=self.materials_root).build("matter-1", {
            "schema_version": "1.0",
            "sources": [{"source_path": "scan.png", "media_type": "image/png", "expected_pages": 1}],
        })
        self.assertEqual(manifest["usable_count"], 0)
        self.assertIn("ocr_engine_not_configured", manifest["open_gaps"])

    def test_no_size_cap_blocks_real_work(self) -> None:
        # 60MB of text used to be rejected by an arbitrary cap (§11.1).
        big = ("大额借款事实与流水核对。" * 40 + "\n") * 24_000
        (self.materials_root / "matter-1/big.txt").write_text(big[:60 * 1024 * 1024], encoding="utf-8")
        manifest = MaterialManifestBuilder(self.store, material_root=self.materials_root).build("matter-1", {
            "schema_version": "1.0",
            "sources": [{"source_path": "big.txt", "media_type": "text/plain", "expected_pages": 1}],
        })
        self.assertEqual(manifest["usable_count"], 1)


class DeadlineAnchorTests(unittest.TestCase):
    """SPLIT-LOCAL-3 §11.3 / H5: anchors are separate events, calendar units."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root / "state")
        self.hub = ProviderHub(self.store, knowledge_provider=SyntheticKnowledgeProvider())

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _matter_with_event(self, matter_id: str, fields: dict) -> str:
        event = {
            "schema_version": "1.0", "event_id": f"event-{matter_id}",
            "event_type": "LIMITATIONS", **fields,
            "source_refs": ["cas://" + "a" * 64], "open_gaps": [],
        }
        event_ref = f"cas://{self.store.cas.put_bytes(_canonical(event))['sha256']}"
        profile = {
            "schema_version": "1.0", "matter_id": matter_id, "title": "matter",
            "client_objectives": ["t"], "party_refs": [],
            "representation_profile_ref": None, "procedural_context_ref": None,
            "procedural_event_refs": [event_ref], "open_gaps": [],
        }
        profile_ref = f"cas://{self.store.cas.put_bytes(_canonical(profile))['sha256']}"
        self.store.create_matter(matter_id, profile_ref)
        return event_ref

    def _deadline(self, matter_id: str, rule_changes: dict, event_fields: dict) -> dict:
        response = self.hub.execute(
            task_id=f"knowledge-{matter_id}-{abs(hash(tuple(sorted(rule_changes.items()))))}",
            matter_id=matter_id, operation="KNOWLEDGE_QUERY",
            input_value={
                "schema_version": "1.0", "query": "诉讼期限", "as_of": "2026-08-22T12:00:00+08:00",
                "jurisdiction": "fujian", "include_historical": True,
            },
        )
        snapshot_ref = response["artifact_ref"]
        event_ref = self._matter_with_event(matter_id, event_fields)
        return self.hub.execute(
            task_id=f"deadline-{matter_id}-{abs(hash(tuple(sorted(rule_changes.items()))))}",
            matter_id=matter_id,
            operation="CALCULATE_STATUTORY_DEADLINE",
            input_value={
                "schema_version": "1.0", "rule_claim_ref": "claim://current",
                "knowledge_snapshot_ref": snapshot_ref, "trigger_event_ref": event_ref,
            },
        )["receipt"]

    def test_five_year_limitations_anchor_on_conduct_not_service(self) -> None:
        # H5: conduct 2021-08-04, suit filed 2026-07; the August service and
        # September hearing must not turn a timely suit into a stale one.
        # The synthetic provider's rule is retuned via a subclass.
        original_fetch = SyntheticKnowledgeProvider.fetch

        def tuned_fetch(self, query):
            response = original_fetch(self, query)
            rule = response["claims"][0]["deadline_rule"]
            rule.update({
                "duration_days": 5, "duration_unit": "years",
                "event_time_field": "occurred_at", "start_offset_days": 0,
                "boundary_inclusive": False,
            })
            return response

        SyntheticKnowledgeProvider.fetch = tuned_fetch
        try:
            receipt = self._deadline("matter-h5", {}, {
                "occurred_at": "2021-08-04T09:00:00+08:00",
                "aware_at": "2021-08-10T09:00:00+08:00",
                "filed_at": "2026-07-06T09:00:00+08:00",
                "served_at": "2026-08-20T09:00:00+08:00",
                "hearing_at": "2026-09-10T09:00:00+08:00",
            })
        finally:
            SyntheticKnowledgeProvider.fetch = original_fetch
        self.assertEqual(receipt["event_time_field"], "occurred_at")
        self.assertTrue(receipt["trigger_at"].startswith("2021-08-04"))
        self.assertTrue(receipt["expires_at"].startswith("2026-08-04"))
        # Filed 2026-07-06 falls before the 2026-08-04 expiry: timely.
        self.assertLess("2026-07-06", receipt["expires_at"][:10])

    def test_calendar_year_is_not_365_days_and_months_clamp(self) -> None:
        # 2023-07-01 + 1 calendar year = 2024-07-01 (a 366-day span), not the
        # 365-day 2024-06-30; Jan 31 + 1 month clamps to Feb 28.
        original_fetch = SyntheticKnowledgeProvider.fetch

        def make_tuned(unit: int, unit_name: str):
            def tuned_fetch(self, query):
                response = original_fetch(self, query)
                rule = response["claims"][0]["deadline_rule"]
                rule.update({
                    "duration_days": unit, "duration_unit": unit_name,
                    "event_time_field": "served_at", "start_offset_days": 0,
                    "boundary_inclusive": False,
                })
                return response
            return tuned_fetch

        cases = (
            (1, "years", "2023-07-01T00:00:00+08:00", "2024-07-01"),
            (1, "months", "2026-01-31T00:00:00+08:00", "2026-02-28"),
        )
        try:
            for unit, unit_name, anchor, expected in cases:
                SyntheticKnowledgeProvider.fetch = make_tuned(unit, unit_name)
                with self.subTest(expected=expected):
                    receipt = self._deadline(f"matter-{expected}", {}, {
                        "occurred_at": anchor, "served_at": anchor,
                    })
                    self.assertTrue(receipt["expires_at"].startswith(expected), receipt["expires_at"])
        finally:
            SyntheticKnowledgeProvider.fetch = original_fetch


if __name__ == "__main__":
    unittest.main()
