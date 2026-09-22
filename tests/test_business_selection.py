"""Route-1 H01/H11: I0 custody, selection pointers and atomic delivery finish."""

from __future__ import annotations

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.application.service import ApplicationService  # noqa: E402
from legal_harness.state.matter_store import MatterConflictError, MatterStore  # noqa: E402
from tests.helpers.runtime_fixture import baseline_request  # noqa: E402


def payload(threshold: str = "800") -> dict:
    context = {key: "not_applicable" for key in (
        "request", "jurisdiction", "event_time", "decision_time", "procedure",
        "stage", "party", "issue", "scenario", "profile", "law_version",
        "interpretation", "rulepack_version", "engine_version", "model_version",
        "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
    )}
    return {
        "context": context,
        "spec": {"parties": ["甲", "乙"]},
        "model": {"principal": "1000", "threshold": threshold},
        "requirement": {"requirement_id": "req-1"},
        "sources": {}, "assets": {},
        "execution_profile": {"profile": "conditional_principal/1"},
    }


class CustodyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root)
        self.store.create_matter("m1", "cas://" + "a" * 64)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_snapshot_is_idempotent_and_content_addressed(self) -> None:
        first = self.store.record_business_input_snapshot("m1", "t1", payload(), established_by="USER")
        second = self.store.record_business_input_snapshot("m1", "t1", payload(), established_by="USER")
        self.assertEqual(first["snapshot_ref"], second["snapshot_ref"])
        changed = self.store.record_business_input_snapshot(
            "m1", "t1", payload(threshold="700"), established_by="USER",
        )
        self.assertNotEqual(first["snapshot_ref"], changed["snapshot_ref"])

    def test_unknown_matter_refused(self) -> None:
        with self.assertRaises(KeyError):
            self.store.record_business_input_snapshot("nope", "t1", payload(), established_by="USER")

    def test_snapshot_recovery_matches_payload(self) -> None:
        snap = self.store.record_business_input_snapshot("m1", "t1", payload(), established_by="USER")
        recovered = self.store.business_snapshot(snap["snapshot_ref"], matter_id="m1")
        self.assertEqual(recovered["payload"]["model"]["threshold"], "800")

    def test_cross_matter_snapshot_read_refused(self) -> None:
        self.store.create_matter("m2", "cas://" + "b" * 64)
        snap = self.store.record_business_input_snapshot("m1", "t1", payload(), established_by="USER")
        with self.assertRaises(MatterConflictError):
            self.store.business_snapshot(snap["snapshot_ref"], matter_id="m2")

    def test_illegal_payload_rejected(self) -> None:
        bad = payload()
        bad["model"]["threshold"] = "expected-880"
        with self.assertRaises(ValueError):
            self.store.record_business_input_snapshot("m1", "t1", bad, established_by="USER")
        bad = payload()
        bad["model"]["expected"] = "880"
        with self.assertRaises(ValueError):
            self.store.record_business_input_snapshot("m1", "t1", bad, established_by="USER")


class SelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root)
        self.store.create_matter("m1", "cas://" + "a" * 64)
        self.snap = self.store.record_business_input_snapshot(
            "m1", "t1", payload(), established_by="USER",
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_first_selection_then_stale_expectation_refused(self) -> None:
        selection = self.store.select_business_input(
            "m1", "t1", self.snap["snapshot_ref"],
            expected_current_revision=0, established_by="USER",
        )
        self.assertEqual(selection["revision"], 1)
        # Same-version parameter replacement may not slip past the pointer:
        # the caller must acknowledge the current revision (BC04).
        with self.assertRaises(MatterConflictError):
            self.store.select_business_input(
                "m1", "t1", self.snap["snapshot_ref"],
                expected_current_revision=0, established_by="USER",
            )

    def test_user_parameter_change_is_a_legal_new_revision(self) -> None:
        self.store.select_business_input(
            "m1", "t1", self.snap["snapshot_ref"],
            expected_current_revision=0, established_by="USER",
        )
        changed = self.store.record_business_input_snapshot(
            "m1", "t1", payload(threshold="700"), established_by="USER",
        )
        second = self.store.select_business_input(
            "m1", "t1", changed["snapshot_ref"],
            expected_current_revision=1, established_by="RUN_TO_COMPLETE",
        )
        self.assertEqual(second["revision"], 2)
        self.assertEqual(second["established_by"], "RUN_TO_COMPLETE")
        history = self.store.business_selection_history("m1", "t1")
        self.assertEqual([row["revision"] for row in history], [1, 2])
        # Old revision stays readable history.
        self.assertIsNotNone(history[0]["superseded_at"])

    def test_restart_recovers_selection_from_disk(self) -> None:
        self.store.select_business_input(
            "m1", "t1", self.snap["snapshot_ref"],
            expected_current_revision=0, established_by="USER",
        )
        # A fresh instance over the same state root (process restart).
        revived = MatterStore(self.root)
        selection = revived.current_business_selection("m1", "t1")
        self.assertIsNotNone(selection)
        self.assertEqual(selection["revision"], 1)
        snapshot = revived.business_snapshot(selection["snapshot_ref"], matter_id="m1")
        self.assertEqual(snapshot["payload"]["model"]["threshold"], "800")


class DeliveryFinishTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.service = ApplicationService(self.root)
        self.store = self.service.store
        response = self.service.start(baseline_request(
            interaction_mode="RUN_TO_COMPLETE", matter_id="m1", task_id="t-run",
            materials_manifest_ref=None,
        ))
        self.run_id = str(response["start_receipt"]["run_id"])
        self.snap = self.store.record_business_input_snapshot(
            "m1", "t1", payload(), established_by="RUN_TO_COMPLETE",
        )
        self.store.select_business_input(
            "m1", "t1", self.snap["snapshot_ref"],
            expected_current_revision=0, established_by="RUN_TO_COMPLETE",
            run_id=self.run_id,
        )
        self.link = self.store.link_business_run(
            "m1", self.run_id, "t1", harness_contract_version="jc-harness-local/1",
        )
        self.jc_run_ref = "jc-run-1"
        self.store.attach_business_run_result(
            self.link["link_id"], jc_run_ref=self.jc_run_ref,
            checker_profile="checker/1",
            result={"business_results": [{"task_id": "t1", "completion": "EXACT"}]},
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _bindings(self) -> dict:
        data = b"conditional principal text"
        digest = self.store.cas.digest(data)
        self.store.cas.put_bytes(data)
        return {"conditional_principal.txt": {"sha256": digest, "length": len(data)}}

    def test_finalize_requires_verified_check_and_matching_bindings(self) -> None:
        bindings = self._bindings()
        check = self.store.record_business_delivery_check(
            "m1", self.run_id, "t1", jc_run_ref=self.jc_run_ref,
            artifact_bindings=bindings,
        )
        # A PENDING (not yet verified) check can never finish.
        with self.assertRaises(MatterConflictError):
            self.store.finalize_business_delivery(
                check["check_id"], expected_selection_revision=1,
                artifact_bindings=bindings,
            )

    def test_superseded_selection_marks_checks_stale_and_refuses_old_finish(self) -> None:
        bindings = self._bindings()
        check = self.store.record_business_delivery_check(
            "m1", self.run_id, "t1", jc_run_ref=self.jc_run_ref,
            artifact_bindings=bindings, status="VERIFIED",
            verification_ref="verify://1",
        )
        # User picks a new input revision after verification (BC27).
        changed = self.store.record_business_input_snapshot(
            "m1", "t1", payload(threshold="700"), established_by="USER",
        )
        self.store.select_business_input(
            "m1", "t1", changed["snapshot_ref"],
            expected_current_revision=1, established_by="USER",
        )
        stored = self.store.business_delivery_check(check["check_id"])
        self.assertEqual(stored["status"], "STALE")
        with self.assertRaises(MatterConflictError):
            self.store.finalize_business_delivery(
                check["check_id"], expected_selection_revision=1,
                artifact_bindings=bindings,
            )

    def test_completed_delivery_is_immutable_and_bound_to_selection(self) -> None:
        bindings = self._bindings()
        check = self.store.record_business_delivery_check(
            "m1", self.run_id, "t1", jc_run_ref=self.jc_run_ref,
            artifact_bindings=bindings, status="VERIFIED",
            verification_ref="verify://1",
        )
        done = self.store.finalize_business_delivery(
            check["check_id"], expected_selection_revision=1,
            artifact_bindings=bindings,
        )
        self.assertEqual(done["status"], "COMPLETED")
        with self.assertRaises(MatterConflictError):
            self.store.update_business_delivery_check(
                check["check_id"], status="REJECTED", reasons=["tamper"],
            )
        # A replayed identical finalize is a no-op, not a second completion.
        replay = self.store.finalize_business_delivery(
            check["check_id"], expected_selection_revision=1,
            artifact_bindings=bindings,
        )
        self.assertEqual(replay["status"], "COMPLETED")

    def test_changed_bytes_after_verification_refuse_to_finish(self) -> None:
        bindings = self._bindings()
        check = self.store.record_business_delivery_check(
            "m1", self.run_id, "t1", jc_run_ref=self.jc_run_ref,
            artifact_bindings=bindings, status="VERIFIED",
            verification_ref="verify://1",
        )
        tampered = b"tampered text"
        digest = self.store.cas.digest(tampered)
        with self.assertRaises(MatterConflictError):
            self.store.finalize_business_delivery(
                check["check_id"], expected_selection_revision=1,
                artifact_bindings={
                    "conditional_principal.txt": {"sha256": digest, "length": len(tampered)},
                },
            )
        stored = self.store.business_delivery_check(check["check_id"])
        self.assertEqual(stored["status"], "STALE")


class MigrationTests(unittest.TestCase):
    """v9 → v10 → v11 → v12 additive migration keeps every pre-existing record."""

    def setUp(self) -> None:
        import sqlite3

        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        core = self.root / "core"
        core.mkdir(parents=True)
        connection = sqlite3.connect(core / "matter-store.sqlite3")
        connection.execute(
            "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO metadata VALUES('schema_version','9')")
        connection.execute(
            "CREATE TABLE matters (matter_id TEXT PRIMARY KEY, profile_ref TEXT NOT NULL,"
            " revision INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO matters VALUES('old-matter','cas://x',1,'2026-01-01','2026-01-01')"
        )
        connection.commit()
        connection.close()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_v9_root_migrates_additively_and_keeps_data(self) -> None:
        import sqlite3

        store = MatterStore(self.root)
        self.assertEqual(store.matter("old-matter")["matter_id"], "old-matter")
        self.assertEqual(store.business_delivery_checks_for_run("none"), [])
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            version = connection.execute(
                "SELECT value FROM metadata WHERE key='schema_version'",
            ).fetchone()[0]
            law_check_table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name='law_check_snapshots'",
            ).fetchone()
        self.assertEqual(version, "12")
        # The v11→v12 step must land on a pre-existing root, not only a fresh one.
        self.assertIsNotNone(law_check_table)

    def test_migration_is_idempotent(self) -> None:
        MatterStore(self.root)
        again = MatterStore(self.root)
        self.assertEqual(again.matter("old-matter")["matter_id"], "old-matter")

    def test_pre_v9_root_still_rejected(self) -> None:
        import sqlite3

        database = self.root / "core" / "matter-store.sqlite3"
        connection = sqlite3.connect(database)
        connection.execute("UPDATE metadata SET value='8' WHERE key='schema_version'")
        connection.commit()
        connection.close()
        with self.assertRaisesRegex(Exception, "matter_store_schema_unsupported"):
            MatterStore(self.root)


if __name__ == "__main__":
    unittest.main()
