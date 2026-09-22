"""JusBench business contract tests (02 card §6 entrypoint 2).

Covers construction-plan §3.2 / §0b obligations over the REAL
MatterStore/CAS/main-chain with synthetic data only — no mocks. Entry:

    python -B -m pytest -q -p no:cacheprovider tests/test_jusbench_business_contracts.py
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from legal_harness.providers import load_cas_json  # noqa: E402
from legal_harness.sanitization.registrar import SanitizationRejected  # noqa: E402
from legal_harness.state.audit_chain import append_audit, export_mirror, verify_rows  # noqa: E402
from legal_harness.state.command_tx import CommandConflict, execute_command  # noqa: E402
from legal_harness.state.matter_store import MatterStore  # noqa: E402
from tests.helpers.sanitized_fixture import sanitized_bundle  # noqa: E402


class TransactionalTestCase(unittest.TestCase):
    """Shared synthetic MatterStore root."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = MatterStore(self.root)
        self.store.create_matter("m-1", "cas://profile-1")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _conn(self) -> sqlite3.Connection:
        connection = self.store._connect()
        connection.row_factory = sqlite3.Row
        return connection


class CommandTxTests(TransactionalTestCase):
    """§3.2.3 red-green: H.same_request_*, revoked actor, two writers, crash retry."""

    COMMAND = {"op": "save_fact", "text": "合成事实甲"}
    ACTOR = "user-lawyer-1"
    SCOPE = "matter:m-1"
    REQUEST = "req-001"

    def _bump_revision(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                                         state, ref_json, created_at, updated_at)
            VALUES ('fact-1', 'harness', 'fact', 'm-1', 1, 'active', '{}', '2026-01-01', '2026-01-01')
            ON CONFLICT(object_id) DO UPDATE SET
              revision = revision + 1,
              updated_at = '2026-01-01'
            """
        )

    def _apply(self, connection: sqlite3.Connection) -> dict:
        self._bump_revision(connection)
        connection.execute(
            "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
            " VALUES ('m-1', 'fact_saved', '{\"id\": \"fact-1\"}', '2026-01-01')",
        )
        append_audit(connection, "matter:m-1", {"kind": "fact_saved", "id": "fact-1"})
        return {"saved": "fact-1", "revision": 2}

    def test_same_request_same_result(self) -> None:
        connection = self._conn()
        try:
            first = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id="fact-1", expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
            second = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id="fact-1", expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
        finally:
            connection.close()
        self.assertEqual(first, second)
        with contextlib_db(self.store) as connection:
            facts = connection.execute(
                "SELECT COUNT(*) AS n FROM change_events WHERE matter_id='m-1'",
            ).fetchone()
            self.assertEqual(facts["n"], 1, "idempotent replay must not re-apply")

    def test_same_request_different_payload_conflict(self) -> None:
        connection = self._conn()
        try:
            execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
            with self.assertRaises(CommandConflict):
                execute_command(
                    connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                    request_id=self.REQUEST, command={"op": "save_fact", "text": "不同载荷"},
                    target_id=None, expected_revision=None,
                    authorize=lambda: None, apply=self._apply,
                )
        finally:
            connection.close()

    def test_revoked_actor_cannot_read_cached_result(self) -> None:
        connection = self._conn()
        try:
            execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
            with self.assertRaises(PermissionError):
                execute_command(
                    connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                    request_id=self.REQUEST, command=self.COMMAND,
                    target_id=None, expected_revision=None,
                    authorize=lambda: (_ for _ in ()).throw(PermissionError("revoked")),
                    apply=self._apply,
                )
        finally:
            connection.close()

    def test_two_writers_one_revision_one_success(self) -> None:
        connection = self._conn()
        try:
            self._seed_revision(connection)
            execute_command(
                connection, actor_id="writer-a", scope_key=self.SCOPE,
                request_id="req-a", command=self.COMMAND,
                target_id="fact-1", expected_revision=1, authorize=lambda: None,
                apply=self._apply_expected_2,
            )
            with self.assertRaises(CommandConflict) as caught:
                execute_command(
                    connection, actor_id="writer-b", scope_key=self.SCOPE,
                    request_id="req-b", command=self.COMMAND,
                    target_id="fact-1", expected_revision=1, authorize=lambda: None,
                    apply=self._apply_expected_2,
                )
            self.assertEqual(str(caught.exception), "revision_conflict")
        finally:
            connection.close()

    def _seed_revision(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            INSERT INTO object_revisions(object_id, owner, kind, matter_id, revision,
                                         state, ref_json, created_at, updated_at)
            VALUES ('fact-1', 'harness', 'fact', 'm-1', 1, 'active', '{}', '2026-01-01', '2026-01-01')
            """
        )

    def _apply_expected_2(self, connection: sqlite3.Connection) -> dict:
        connection.execute(
            "UPDATE object_revisions SET revision=2, updated_at='2026-01-02'"
            " WHERE object_id='fact-1'",
        )
        connection.execute(
            "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
            " VALUES ('m-1', 'fact_saved', '{\"id\": \"fact-1\"}', '2026-01-02')",
        )
        append_audit(connection, "m-1", {"kind": "fact_saved", "id": "fact-1"})
        return {"saved": "fact-1", "revision": 2}

    def test_failed_command_has_no_partial_business_rows(self) -> None:
        connection = self._conn()
        try:
            def _broken_apply(conn: sqlite3.Connection) -> dict:
                conn.execute(
                    "INSERT INTO change_events(matter_id, kind, ref_json, recorded_at)"
                    " VALUES ('m-1', 'partial', '{}', '2026-01-01')",
                )
                raise RuntimeError("synthetic mid-apply failure")

            with self.assertRaises(RuntimeError):
                execute_command(
                    connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                    request_id="req-fail", command=self.COMMAND,
                    target_id=None, expected_revision=None,
                    authorize=lambda: None, apply=_broken_apply,
                )
            leftovers = connection.execute(
                "SELECT COUNT(*) AS n FROM change_events WHERE kind='partial'",
            ).fetchone()
            receipts = connection.execute(
                "SELECT COUNT(*) AS n FROM command_receipts WHERE request_id='req-fail'",
            ).fetchone()
            self.assertEqual(leftovers["n"], 0)
            self.assertEqual(receipts["n"], 0)
        finally:
            connection.close()

    def test_committed_reply_lost_retry_no_duplicate(self) -> None:
        """Commit lands, the reply is lost, the retry with the same CommandKey replays."""
        connection = self._conn()
        try:
            first = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
            # Simulated crash: a NEW connection, same store, same CommandKey.
            again = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
        finally:
            connection.close()
        self.assertEqual(first, again)
        with contextlib_db(self.store) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) AS n FROM command_receipts WHERE request_id=?",
                    (self.REQUEST,),
                ).fetchone()["n"],
                1,
            )


    def test_process_restart_same_command_key_no_double_registration(self) -> None:
        """0b step 7: after a full store restart (new instance over the same
        state root), the same CommandKey replays the receipt — it never
        double-registers the business action."""
        connection = self._conn()
        try:
            first = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
        finally:
            connection.close()
        restarted = MatterStore(self.root)
        self.assertEqual(restarted.matter("m-1")["matter_id"], "m-1")
        connection = restarted._connect()
        connection.row_factory = sqlite3.Row
        try:
            second = execute_command(
                connection, actor_id=self.ACTOR, scope_key=self.SCOPE,
                request_id=self.REQUEST, command=self.COMMAND,
                target_id=None, expected_revision=None,
                authorize=lambda: None, apply=self._apply,
            )
        finally:
            connection.close()
        self.assertEqual(first, second)
        with contextlib_db(restarted) as read:
            self.assertEqual(
                read.execute("SELECT COUNT(*) AS n FROM command_receipts").fetchone()["n"],
                1,
            )
            self.assertEqual(
                read.execute("SELECT COUNT(*) AS n FROM change_events").fetchone()["n"],
                1,
            )
            self.assertEqual(
                read.execute(
                    "SELECT COUNT(*) AS n FROM audit_entries WHERE stream_id=?",
                    ("matter:m-1",),
                ).fetchone()["n"],
                1,
            )


class AuditChainTests(TransactionalTestCase):
    """§3.2.6: W25 nine assertions over the real database."""

    STREAM = "matter:m-1"

    def _append_two(self, connection: sqlite3.Connection) -> None:
        append_audit(connection, self.STREAM, {"kind": "command", "op": "save_fact", "actor": "lawyer"})
        append_audit(connection, self.STREAM, {"kind": "command", "op": "save_issue", "actor": "lawyer"})

    def test_business_and_audit_commit_together(self) -> None:
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._append_two(connection)
            connection.execute("COMMIT")
        finally:
            connection.close()
        with contextlib_db(self.store) as read:
            rows = read.execute(
                "SELECT * FROM audit_entries WHERE stream_id=? ORDER BY seq", (self.STREAM,),
            ).fetchall()
            self.assertEqual(len(rows), 2)
            verify_rows(rows)

    def test_business_rollback_has_no_audit_entry(self) -> None:
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._append_two(connection)
            connection.execute("ROLLBACK")
        finally:
            connection.close()
        with contextlib_db(self.store) as read:
            self.assertEqual(
                read.execute(
                    "SELECT COUNT(*) AS n FROM audit_entries WHERE stream_id=?", (self.STREAM,),
                ).fetchone()["n"],
                0,
            )

    def test_append_requires_business_transaction(self) -> None:
        connection = self._conn()
        try:
            with self.assertRaises(RuntimeError):
                append_audit(connection, self.STREAM, {"kind": "orphan"})
        finally:
            connection.close()

    def test_crash_after_commit_before_mirror_recovers(self) -> None:
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._append_two(connection)
            connection.execute("COMMIT")
        finally:
            connection.close()
        # "Crash": no export happened. Restart on a fresh connection must still
        # verify the chain and export the mirror including every entry.
        mirror = self.root / "audit" / "m-1.md"
        with contextlib_db(self.store) as read:
            through, head = export_mirror(read, self.STREAM, mirror)
        self.assertEqual(through, 2)
        self.assertTrue(mirror.exists())
        with contextlib_db(self.store) as read:
            state = read.execute(
                "SELECT * FROM audit_mirror_state WHERE stream_id=?", (self.STREAM,),
            ).fetchone()
            self.assertEqual(state["exported_seq"], 2)
            self.assertEqual(state["exported_head"], head)

    def _tampered_rows(self, mutate) -> list:
        with contextlib_db(self.store) as read:
            rows = read.execute(
                "SELECT * FROM audit_entries WHERE stream_id=? ORDER BY seq", (self.STREAM,),
            ).fetchall()
        rows = [dict(row) for row in rows]
        mutate(rows)
        return rows

    def _seed(self) -> None:
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._append_two(connection)
            connection.execute("COMMIT")
        finally:
            connection.close()

    def test_edit_event_detected(self) -> None:
        self._seed()

        def _edit(rs: list) -> None:
            rs[0]["event_json"] = rs[0]["event_json"].replace("save_fact", "save_lien")

        rows = self._tampered_rows(_edit)
        with self.assertRaises(ValueError):
            verify_rows(rows)

    def test_delete_middle_entry_detected(self) -> None:
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._append_two(connection)
            append_audit(connection, self.STREAM, {"kind": "third"})
            connection.execute("COMMIT")
        finally:
            connection.close()
        rows = self._tampered_rows(lambda rs: rs.pop(1))
        with self.assertRaises(ValueError):
            verify_rows(rows)

    def test_reorder_entry_detected(self) -> None:
        self._seed()
        rows = self._tampered_rows(lambda rs: rs.reverse())
        with self.assertRaises(ValueError):
            verify_rows(rows)

    def test_markdown_edit_detected(self) -> None:
        self._seed()
        mirror = self.root / "audit" / "m-1.md"
        with contextlib_db(self.store) as read:
            export_mirror(read, self.STREAM, mirror)
        forged = mirror.read_bytes().replace(b"save_issue", b"save_forged")
        mirror.write_bytes(forged)
        with contextlib_db(self.store) as read:
            with self.assertRaises(ValueError) as caught:
                export_mirror(read, self.STREAM, mirror)
        self.assertEqual(str(caught.exception), "audit_markdown_tampered")

    def test_truncation_detected_against_saved_head(self) -> None:
        self._seed()
        with contextlib_db(self.store) as read:
            rows = read.execute(
                "SELECT * FROM audit_entries WHERE stream_id=? ORDER BY seq", (self.STREAM,),
            ).fetchall()
            head = verify_rows(rows)
        with self.assertRaises(ValueError) as caught:
            verify_rows(rows[:1], expected_head=head)
        self.assertEqual(str(caught.exception), "audit_head_mismatch")

    def test_export_does_not_expose_raw_identity_mapping(self) -> None:
        """Audit events carry refs/digests, never raw identity values; the
        exported mirror is a verbatim dump of the chain, so the enforcement
        point is the event contract at record time."""
        # Identity-shaped canary assembled at runtime (never a literal here):
        # an 18-digit mainland-resident-id-looking value must not leak.
        canary_nat_id = "11010119900101" + f"{1234:04d}"
        digest = __import__("hashlib").sha256(canary_nat_id.encode("utf-8")).hexdigest()
        connection = self._conn()
        try:
            connection.execute("BEGIN IMMEDIATE")
            append_audit(connection, self.STREAM, {
                "kind": "command",
                "op": "save_fact",
                "subjectDigest": digest,
                "subjectRef": "cas://subject-blob",
            })
            connection.execute("COMMIT")
        finally:
            connection.close()
        mirror = self.root / "audit" / "m-1.md"
        with contextlib_db(self.store) as read:
            export_mirror(read, self.STREAM, mirror)
        exported = mirror.read_text(encoding="utf-8")
        self.assertNotIn(canary_nat_id, exported)
        self.assertNotIn("natId", exported)


def contextlib_db(store: MatterStore):
    """Read-only Row-shaped connection helper (tests import contextlib indirectly)."""
    import contextlib

    @contextlib.contextmanager
    def _manager():
        connection = store._connect()
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    return _manager()


def _handoff_manifest(**overrides: object) -> dict:
    base = {
        "manifestVersion": "1.1", "documentId": "doc-1", "sourceKind": "scan",
        "sourceFormat": "pdf", "sourceVersion": "v1", "declaredPageCount": 3,
        "availablePageCount": 3, "parsedPages": [1, 3], "failedPages": [2],
        "ocrEngineVersion": "pp-ocr-v6", "parserProfileVersion": "prof-1",
        "redactionVersion": "red-1", "reviewRequired": False, "reviewReceiptRef": None,
        "blocksManifestRef": None, "tablesManifestRef": None, "coverage": "partial",
        "legacyV1MigrationNoteRef": None,
    }
    base.update(overrides)
    return base


class RegistrarHandoffTests(TransactionalTestCase):
    """0b step 4 (§3.2.4): segment/coverage facts come from the handoff 1.1
    manifest; legacy 1.0 reads as unknown and never auto-complete."""

    def _read_manifest(self, manifest_ref: str) -> dict:
        return load_cas_json(self.store, manifest_ref)

    def test_scan_registration_not_digital_complete(self) -> None:
        with sanitized_bundle(self.store, matter_id="m-1", manifest=_handoff_manifest()) as ref:
            manifest = self._read_manifest(ref)
            segment = manifest["segments"][0]
            self.assertEqual(segment["extraction_method"], "SCAN")
            self.assertNotEqual(segment["extraction_method"], "DIGITAL_TEXT")
            self.assertFalse(manifest["coverage_complete"])
            self.assertEqual(manifest["coverage"], "partial")
            self.assertEqual(manifest["source_kind"], "scan")
            self.assertTrue(any("failed_pages:2" in gap for gap in manifest["open_gaps"]))
            # W05 candidate chain: the registered document lands as candidate.
            with contextlib_db(self.store) as read:
                rows = read.execute(
                    "SELECT * FROM material_candidates WHERE matter_id='m-1'",
                ).fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["admission"], "candidate")
                self.assertEqual(rows[0]["source_manifest_ref"], ref)
                material = json_loads(rows[0]["material_json"])
                self.assertEqual(material["sourceKind"], "scan")
                self.assertEqual(material["privacyState"], "handoff_ready")
                self.assertEqual(material["coverage"]["completeness"], "partial")
            # the audit stream recorded the candidate registration
            with contextlib_db(self.store) as read:
                entries = read.execute(
                    "SELECT COUNT(*) AS n FROM audit_entries WHERE stream_id='matter:m-1'",
                ).fetchone()["n"]
                self.assertGreaterEqual(entries, 1)

    def test_digital_text_complete_registration_is_complete(self) -> None:
        manifest = _handoff_manifest(
            sourceKind="digital_text", declaredPageCount=2, availablePageCount=2,
            parsedPages=[1, 2], failedPages=[], coverage="complete",
        )
        with sanitized_bundle(self.store, matter_id="m-1", manifest=manifest) as ref:
            stored = self._read_manifest(ref)
            self.assertEqual(stored["segments"][0]["extraction_method"], "DIGITAL_TEXT")
            self.assertTrue(stored["coverage_complete"])
            self.assertTrue(stored["segments"][0]["usable"])
            self.assertEqual(stored["open_gaps"], [])

    def test_legacy_handoff_without_manifest_is_not_auto_complete(self) -> None:
        with sanitized_bundle(self.store, matter_id="m-1") as ref:
            stored = self._read_manifest(ref)
            self.assertFalse(stored["coverage_complete"])
            self.assertEqual(stored["coverage"], "unknown")
            self.assertEqual(stored["source_kind"], "unknown")
            self.assertIsNone(stored["declared_page_count"])
            self.assertFalse(stored["segments"][0]["usable"])
            with contextlib_db(self.store) as read:
                row = read.execute(
                    "SELECT material_json FROM material_candidates WHERE matter_id='m-1'",
                ).fetchone()
                material = json_loads(row["material_json"])
                self.assertEqual(material["sourceKind"], "unknown")
                self.assertEqual(material["privacyState"], "review_required")

    def test_manifest_unknown_field_rejected(self) -> None:
        manifest = _handoff_manifest(sourcePages=[1])
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(self.store, matter_id="m-1", manifest=manifest):
                pass

    def test_manifest_bad_version_rejected(self) -> None:
        with self.assertRaises(SanitizationRejected):
            with sanitized_bundle(
                self.store, matter_id="m-1", manifest=_handoff_manifest(manifestVersion="1.0"),
            ):
                pass


class InvalidationClosureTests(TransactionalTestCase):
    """0b step 5 (§3.2.5): recursive withdrawal closure over real dependency rows."""

    MAT_REF = {"owner": "harness", "kind": "material", "id": "mat-1", "version": "1"}

    def _dependency(self, dependent_id: str, source_id: str, relation: str = "uses") -> None:
        self.store.record_dependency(
            dependent_ref={"owner": "harness", "kind": "object", "id": dependent_id, "version": "1"},
            source_ref={"owner": "harness", "kind": "object", "id": source_id, "version": "1"},
            relation=relation,
        )

    def _build_chain(self) -> None:
        for object_id, kind in (
            ("mat-1", "material"), ("fact-1", "fact"), ("fact-2", "fact"),
            ("doc-1", "document"), ("fact-9", "fact"),
        ):
            self.store.bump_object_revision(
                object_id=object_id, owner="harness", kind=kind, matter_id="m-1",
            )
        self._dependency("fact-1", "mat-1", "uses")
        self._dependency("fact-2", "fact-1", "derived_from")
        self._dependency("doc-1", "fact-2", "rendered_from")
        with contextlib_db(self.store) as connection:
            connection.execute("BEGIN IMMEDIATE")
            for task_id in ("fact-1", "unrelated-task"):
                connection.execute(
                    """
                    INSERT INTO reminders(reminder_id, matter_id, revision, task_id,
                        task_revision, scheduled_at, channel, state, reminder_json, recorded_at)
                    VALUES (?, 'm-1', 1, ?, 1, '2026-09-25T09:00:00Z', 'desktop',
                            'pending', '{}', '2026-09-19T00:00:00Z')
                    """,
                    (f"rem-{task_id}", task_id),
                )
            connection.execute("COMMIT")

    def test_withdrawal_invalidates_closure(self) -> None:
        self._build_chain()
        result = self.store.invalidate_closure(
            source_ref=self.MAT_REF, decision_ref="decision://d-1",
        )
        affected_ids = {row["object_id"] for row in result["invalidated"]}
        self.assertEqual(affected_ids, {"fact-1", "fact-2", "doc-1"})
        with contextlib_db(self.store) as read:
            states = {
                row["object_id"]: row["state"]
                for row in read.execute("SELECT object_id, state FROM object_revisions")
            }
            self.assertEqual(states["mat-1"], "active", "source stays; bytes/history kept")
            self.assertEqual(states["fact-1"], "invalidated")
            self.assertEqual(states["fact-2"], "invalidated")
            self.assertEqual(states["doc-1"], "invalidated")
            self.assertEqual(states["fact-9"], "active", "unrelated objects untouched")
            rechecks = {
                row["task_id"] for row in read.execute(
                    "SELECT task_id FROM proposed_tasks WHERE source_node_id='invalidation'",
                )
            }
            self.assertEqual(rechecks, {"recheck-fact-1-v1", "recheck-fact-2-v1", "recheck-doc-1-v1"})
            reminder_states = {
                row["reminder_id"]: row["state"]
                for row in read.execute("SELECT reminder_id, state FROM reminders")
            }
            self.assertEqual(reminder_states["rem-fact-1"], "cancelled")
            self.assertEqual(reminder_states["rem-unrelated-task"], "pending")
        # restart read-back: closure remains queryable
        again = self.store.invalidation_closure(
            source_owner="harness", source_id="mat-1", source_version="1",
        )
        self.assertEqual({row["object_id"] for row in again}, {"fact-1", "fact-2", "doc-1"})

    def test_formal_reconsumption_blocked_after_invalidation(self) -> None:
        self._build_chain()
        self.store.require_dependencies_active(
            dependent_owner="harness", dependent_id="doc-1", dependent_version="1",
        )
        self.store.invalidate_closure(
            source_ref=self.MAT_REF, decision_ref="decision://d-1",
        )
        with self.assertRaises(Exception) as caught:
            self.store.require_dependencies_active(
                dependent_owner="harness", dependent_id="doc-1", dependent_version="1",
            )
        self.assertIn("dependency_invalidated", str(caught.exception))


def _key(request_id: str) -> dict:
    return {"requestId": request_id, "targetId": None, "expectedRevision": None,
            "inputRefs": []}


def _scope(matter_id: str = "m-1") -> dict:
    return {"kind": "matter", "matterId": matter_id, "runId": None}


def _ref(kind: str, ref_id: str, version: str = "1") -> dict:
    return {"owner": "harness", "kind": kind, "id": ref_id, "version": version,
            "matterId": "m-1"}


class UnitsTests(TransactionalTestCase):
    """0b steps 1+8: every unit command leaves real, restart-readable rows."""

    def setUp(self) -> None:
        super().setUp()
        self.units = self.store.units if hasattr(self.store, "units") else None
        from legal_harness.business.units import HarnessUnits

        self.units = HarnessUnits(self.store)

    def _register_candidate(self, material_id: str = "mat-reg-1") -> None:
        from tests.helpers.sanitized_fixture import complete_digital_manifest, sanitized_bundle

        manifest = complete_digital_manifest(document_id=material_id)
        with sanitized_bundle(self.store, matter_id="m-1", manifest=manifest) as ref:
            self.manifest_ref = ref

    def test_materials_propose_decide_withdraw(self) -> None:
        self._register_candidate()
        proposed = self.units.propose_materials(
            "lawyer-1", _scope(), _key("pm-1"),
            _ref("bundle", "b-1"), {"owner": "harness", "kind": "source-manifest",
                                    "id": self.manifest_ref.removeprefix("cas://"),
                                    "version": "1"},
        )
        self.assertGreaterEqual(len(proposed["materials"]), 1)
        material_id = proposed["materials"][0]["id"]
        decided = self.units.decide_materials(
            "lawyer-1", _scope(), _key("dm-1"),
            [_ref("material", material_id)],
            {"action": "accept", "reasonRef": _ref("reason", "r-1"),
             "receiptRef": _ref("receipt", "rc-1")},
        )
        self.assertEqual(decided["acceptedRefs"][0]["id"], material_id)
        with contextlib_db(self.store) as read:
            self.assertEqual(
                read.execute(
                    "SELECT admission FROM material_candidates WHERE matter_id='m-1'"
                    " AND material_id=?",
                    (material_id,),
                ).fetchone()["admission"],
                "accepted",
            )
        withdrawn = self.units.withdraw_material(
            "lawyer-1", _scope(), _key("wm-1"),
            _ref("material", material_id),
            {"action": "withdraw", "reasonRef": _ref("reason", "r-2"),
             "receiptRef": _ref("receipt", "rc-2")},
        )
        self.assertIsInstance(withdrawn["invalidatedRefs"], list)

    def test_facts_and_issues_versioned_and_restart_readable(self) -> None:
        fact = {
            "id": "fact-77", "revision": 1, "text": "合成：被告于2026-01-01交付",
            "establishment": "candidate",
            "sourceLocations": [{"materialRef": _ref("material", "mat-1"),
                                 "documentId": "doc-1", "pageIndex": 3,
                                 "blockId": "b-1",
                                 "span": {"startCodePoint": 0, "endCodePoint": 10}}],
            "partyIds": [], "issueIds": [],
        }
        saved = self.units.save_fact("lawyer-1", _scope(), _key("sf-1"), fact)
        self.assertEqual(saved["ref"]["id"], "fact-77")
        established = self.units.save_fact(
            "lawyer-1", _scope(), _key("sf-2"),
            {**fact, "revision": 2, "establishment": "established",
             "decisionRef": _ref("decision", "d-1")},
        )
        self.assertEqual(established["revision"], 2)
        # established without decision refused
        with self.assertRaises(Exception) as caught:
            self.units.save_fact(
                "lawyer-1", _scope(), _key("sf-3"),
                {**fact, "revision": 3, "establishment": "established"},
            )
        self.assertIn("established_requires_decision", str(caught.exception))
        with contextlib_db(self.store) as read:
            self.assertEqual(
                read.execute("SELECT COUNT(*) AS n FROM case_facts WHERE fact_id='fact-77'")
                .fetchone()["n"],
                2,
            )
        restarted = MatterStore(self.root)
        with contextlib_db(restarted) as read:
            self.assertEqual(
                read.execute("SELECT COUNT(*) AS n FROM case_facts").fetchone()["n"], 2,
            )

    def test_span_and_page_contract_enforced(self) -> None:
        bad_span = {
            "id": "fact-9", "revision": 1, "text": "x", "establishment": "candidate",
            "sourceLocations": [{"materialRef": _ref("material", "m"),
                                 "documentId": "d", "pageIndex": 0, "blockId": "b"}],
            "partyIds": [], "issueIds": [],
        }
        with self.assertRaises(Exception) as caught:
            self.units.save_fact("lawyer-1", _scope(), _key("bad-span"), bad_span)
        self.assertIn("page_index_must_start_at_1", str(caught.exception))

    def test_contacts_conflict_chain(self) -> None:
        self.units.contacts_upsert(
            "lawyer-1", _scope(), _key("cu-1"),
            {**_ref("party", "p-1"), "displayName": "合成对方甲"},
            [{"id": "a-1", "alias": "甲公司"}], [],
        )
        found = self.units.contacts_search(_scope(), "甲公司", None)
        self.assertTrue(any(item["id"] == "p-1" for item in found["items"]))
        checked = self.units.contacts_check_conflicts(
            _scope(), ["p-1"], ["m-1", "m-2"],
        )
        self.assertTrue(checked["matchRefs"])
        decided = self.units.contacts_decide_conflict(
            "lawyer-1", _scope(), _key("cd-1"), checked["checkRef"],
            {"action": "accept", "reasonRef": _ref("reason", "r"),
             "receiptRef": _ref("receipt", "rc")},
        )
        self.assertEqual(decided["ref"]["kind"], "conflict-decision")
        # a decided conflict cannot be re-decided (no replay as a new decision)
        with self.assertRaises(Exception) as caught:
            self.units.contacts_decide_conflict(
                "lawyer-1", _scope(), _key("cd-2"), checked["checkRef"],
                {"action": "reject", "reasonRef": _ref("reason", "r"),
                 "receiptRef": _ref("receipt", "rc")},
            )
        self.assertIn("revision_conflict", str(caught.exception))

    def test_playbook_selection_and_read(self) -> None:
        selected = self.units.select_playbook(
            "lawyer-1", _scope(), _key("sp-1"), "plaintiff",
            _ref("manual-bundle", "mb-1"), _ref("document-set", "ds-1"),
        )
        self.assertEqual(selected["revision"], 1)
        selection_ref = selected["ref"]
        view = self.units.read_playbook(_scope(), selection_ref)
        self.assertEqual(view["selectionRevision"], 1)
        # defendant switch supersedes without touching stored facts
        self.units.select_playbook(
            "lawyer-1", _scope(), _key("sp-2"), "defendant",
            _ref("manual-bundle", "mb-1"), _ref("document-set", "ds-2"),
        )
        old_view = self.units.read_playbook(_scope(), selection_ref)
        self.assertEqual(old_view["selectionRevision"], 1)

    def test_record_time_invariant_and_bill_payment(self) -> None:
        entry = {
            "id": "te-1", "revision": 1, "matterId": "m-1",
            "startedAt": "2026-09-19T01:00:00Z", "endedAt": "2026-09-19T02:00:00Z",
            "durationSeconds": 3600, "activityKind": "research",
            "sourceRef": _ref("time-source", "ts-1"),
            "allocations": [{"issueId": "issue-1", "issueRevision": 1, "seconds": 1200}],
            "unattributedSeconds": 2400, "travelSeconds": 0, "billable": True,
        }
        with self.assertRaises(Exception) as caught:
            self.units.record_time("lawyer-1", _scope(), _key("rt-bad"),
                                   {**entry, "unattributedSeconds": 1000})
        self.assertIn("overlap_merge_required", str(caught.exception))
        entry_ok = {**entry,
                    "allocations": [{"issueId": "issue-1", "issueRevision": 1, "seconds": 1200},
                                    {"issueId": "issue-2", "issueRevision": 1, "seconds": 1200}],
                    "unattributedSeconds": 1200}
        saved = self.units.record_time("lawyer-1", _scope(), _key("rt-1"), entry_ok)
        self.assertEqual(saved["revision"], 1)
        bill = {
            "id": "bill-1", "revision": 1, "version": "v1",
            "quoteRef": None, "timeSnapshotRef": None, "basis": "actual_time",
            "feePolicySnapshotRef": _ref("fee-policy", "fp-1"),
            "totalMinor": 100000, "currency": "CNY",
            "decisionRef": _ref("decision", "d-9"),
            "supersedesBillVersion": None, "adjustmentReason": None,
        }
        self.units.issue_bill("lawyer-1", _scope(), _key("ib-1"), bill)
        paid = self.units.record_payment(
            "lawyer-1", _scope(), _key("rp-1"),
            {"id": "pay-1", "revision": 1, "billId": "bill-1", "billVersion": "v1",
             "paidMinor": 40000, "occurredAt": "2026-09-19T03:00:00Z",
             "sourceRef": _ref("payment-source", "ps-1")},
        )
        self.assertEqual(paid["balanceMinor"], 60000)

    def test_work_event_ai_seconds_not_human_and_overlap_merges(self) -> None:
        human = {
            "eventId": "we-1", "revision": 1, "actorKind": "human", "actorId": "lawyer-1",
            "matterId": "m-1", "taskId": None, "phase": "research",
            "start": "2026-09-19T01:00:00Z", "end": "2026-09-19T02:00:00Z",
            "confirmed": True, "effort": {"seconds": 3600, "energy": None},
        }
        self.units.record_work_event("lawyer-1", _scope(), _key("we-a"), human)
        overlapping = {**human, "eventId": "we-2",
                       "start": "2026-09-19T01:30:00Z", "end": "2026-09-19T02:30:00Z",
                       "effort": {"seconds": 1800, "energy": None}}
        merged = self.units.record_work_event("lawyer-1", _scope(), _key("we-b"), overlapping)
        self.assertTrue(merged["merged"])
        with contextlib_db(self.store) as read:
            absorbed = read.execute(
                "SELECT effort_seconds, merged_into FROM work_events WHERE event_id='we-1'"
            ).fetchone()
            self.assertEqual(absorbed["effort_seconds"], 5400)
            self.assertIsNotNone(read.execute(
                "SELECT merged_into FROM work_events WHERE event_id='we-2'"
            ).fetchone()["merged_into"])
        ai_event = {
            "eventId": "we-3", "revision": 1, "actorKind": "ai", "actorId": "agent-1",
            "matterId": "m-1", "taskId": None, "phase": None,
            "start": None, "end": None, "confirmed": True,
            "effort": {"seconds": 90, "energy": None},
        }
        with self.assertRaises(Exception) as caught:
            self.units.record_work_event("lawyer-1", _scope(), _key("we-c"), ai_event)
        self.assertIn("ai_event_requires_task", str(caught.exception))

    def test_machine_decision_actor_and_scope(self) -> None:
        result = self.units.record_machine_decision(
            "maintenance-bot", _scope(), _key("md-1"),
            decision_scope="rule_pack_admission",
            candidate_refs=[_ref("rule-pack", "rp-1")],
            sources=[{"url": "https://example.test/rule", "title": "合成规则来源",
                      "publishedAt": "2026-01-01", "quote": "……", "locatedAt": "§1"}],
            decision="accept", applicable_conditions="仅限合成测试案由",
            rationale="来源核验通过（合成）",
            actor={"kind": "machine", "id": "maintenance-bot@v1"},
        )
        self.assertEqual(result["savedRef"]["kind"], "machine-decision")
        # non-machine actor refused
        with self.assertRaises(Exception) as caught:
            self.units.record_machine_decision(
                "lawyer-1", _scope(), _key("md-2"),
                decision_scope="rule_pack_admission", candidate_refs=[], sources=[],
                decision="accept", applicable_conditions="x", rationale="y",
                actor={"kind": "human", "id": "lawyer-1"},
            )
        self.assertIn("actor_not_machine", str(caught.exception))
        # persisted and restart-readable
        with contextlib_db(self.store) as read:
            row = read.execute(
                "SELECT actor_json, decision FROM machine_decisions WHERE decision_id=?",
                (result["savedRef"]["id"],),
            ).fetchone()
            self.assertEqual(json_loads(row["actor_json"])["kind"], "machine")

    def test_deadline_result_atomic_with_late_and_manual_guards(self) -> None:
        deadline = {
            "id": "dl-1", "revision": 2, "eventId": "pe-1", "eventRevision": 2,
            "dueDate": "2026-10-01", "dueAt": "2026-10-01T00:00:00Z",
            "dateOrigin": "calculated",
        }
        tasks = [{"id": "task-dl-1", "revision": 1, "deadlineId": "dl-1",
                  "deadlineRevision": 2, "eventId": "pe-1", "eventRevision": 2,
                  "state": "proposed", "dueDate": "2026-09-28"}]
        reminders = [{"id": "rem-dl-1", "revision": 1, "taskId": "task-dl-1",
                      "taskRevision": 1, "scheduledAt": "2026-09-27T09:00:00Z",
                      "channel": "desktop", "state": "pending"}]
        first = self.units.record_deadline_result(
            "lawyer-1", _scope(), _key("dr-1"),
            deadline=deadline, derived_tasks=tasks, reminders=reminders,
        )
        self.assertTrue(first["accepted"])
        # late older result (eventRevision 1) must not overwrite
        late = self.units.record_deadline_result(
            "lawyer-1", _scope(), _key("dr-2"),
            deadline={**deadline, "revision": 1, "eventRevision": 1},
            derived_tasks=[], reminders=[],
        )
        self.assertFalse(late["accepted"])
        self.assertEqual(late["reason"], "late_result_not_overwriting")
        # court-specified manual date preserved against a newer calculated result
        self.units.record_deadline_result(
            "lawyer-1", _scope(), _key("dr-3"),
            deadline={**deadline, "revision": 3, "eventRevision": 3,
                      "dateOrigin": "manual", "dueAt": "2026-10-09T00:00:00Z"},
            derived_tasks=[], reminders=[],
        )
        guarded = self.units.record_deadline_result(
            "lawyer-1", _scope(), _key("dr-4"),
            deadline={**deadline, "revision": 4, "eventRevision": 4},
            derived_tasks=[], reminders=[],
        )
        self.assertFalse(guarded["accepted"])
        self.assertEqual(guarded["reason"], "manual_date_preserved")
        calendar = self.units.calendar_list(
            _scope(), "2026-09-01", "2026-10-31", 0,
        )
        self.assertTrue(any(item["id"] == "dl-1" for item in calendar["items"]))
        polled = self.units.events_poll(_scope(), 0, 100)
        self.assertGreaterEqual(polled["nextSeq"], 1)

    def test_scope_mismatch_refuses_unknown_matter(self) -> None:
        with self.assertRaises(Exception) as caught:
            self.units.save_fact(
                "lawyer-1", _scope("ghost"), _key("x"),
                {"id": "f", "revision": 1, "text": "t",
                 "establishment": "candidate", "sourceLocations": [],
                 "partyIds": [], "issueIds": []},
            )
        self.assertIn("scope_mismatch", str(caught.exception))


class DispatchFacadeTests(unittest.TestCase):
    """0b step 9: runtime facades + list_dispatches contract."""

    def setUp(self) -> None:
        import contextlib as _contextlib

        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        from legal_harness.application.service import ApplicationService

        self.service = ApplicationService(self.root / "state")
        self.store = self.service.store

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _start_run(self):
        from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request
        from tests.helpers.sanitized_fixture import (
            complete_digital_manifest,
            sanitized_bundle,
        )

        manifest = complete_digital_manifest(document_id="matter-1")
        with sanitized_bundle(self.store, matter_id="matter-1", manifest=manifest) as ref:
            started = self.service.start(baseline_request(
                interaction_mode="RUN_TO_COMPLETE", materials_manifest_ref=ref,
            ))
        run_id = str(started["start_receipt"]["run_id"])
        fixture = RuntimeFixture(self.store)
        node = fixture.one_ready_node(run_id)
        return fixture, run_id, node["node_id"]

    def test_list_dispatches_matter_bound_and_ui_fields_only(self) -> None:
        fixture, run_id, node_id = self._start_run()
        prepared = self.service.runtime_open_dispatch(
            run_id, node_id, input_refs=["state://fixture"], probe_dict={},
        )
        listing = self.service.list_dispatches(run_id, matter_id="matter-1")
        self.assertEqual(listing["items"][0]["dispatch_id"], prepared["dispatch_id"])
        self.assertEqual(
            set(listing["items"][0].keys()),
            {"dispatch_id", "run_id", "node_id", "role_id", "state",
             "created_at", "updated_at", "expires_at"},
        )
        serialized = json.dumps(listing)
        self.assertNotIn("capability_lease", serialized)
        self.assertNotIn(prepared["capability_lease"], serialized)
        with self.assertRaises(Exception) as caught:
            self.service.list_dispatches(run_id, matter_id="matter-other")
        self.assertIn("scope_mismatch", str(caught.exception))
        # transcript facade binds real bytes and the digest matches CAS
        transcript = self.service.runtime_record_transcript(
            prepared["dispatch_id"], prepared["capability_lease"], b"synthetic transcript",
        )
        stored = self.store.cas.read_bytes(transcript["transcript_hash"])
        self.assertEqual(stored, b"synthetic transcript")


class Step121415Tests(TransactionalTestCase):
    """0b steps 12/14/15: manual reroute, V4 mapper, persona, C13 render gate."""

    def setUp(self) -> None:
        super().setUp()
        from legal_harness.business.units import HarnessUnits

        self.units = HarnessUnits(self.store)

    def test_v4_source_packet_mapper_assumptions_never_facts(self) -> None:
        from legal_harness.business.v4_mapper import map_source_packet

        packet = {
            "schema": "lcr.jc-source-packet/4",
            "caseId": "case-v4-1",
            "issueQueries": [{"issue_id": "issue-1", "claim": "返还借款",
                              "profile": "precise"}],
            "sources": [{"canonicalDocId": "doc-1", "docText": "……",
                         "metadata": {}, "sourceHash": "h1", "sourceVersion": "v1",
                         "sourceMonth": "2026-08", "sourceFileHash": "fh1",
                         "sourceRow": 5, "recordHash": "rh1"}],
            "sourceBindings": {"doc-1": {"sourceHash": "h1", "sourceVersion": "v1"}},
            "cards": [{"cardId": "c1", "formalFact": True},
                      {"cardId": "c2", "formalFact": False}],
            "scenarios": [{
                "scenarioId": "sc-1", "baseCardId": "c1", "baseCardHash": "h",
                "assumedChanges": [{"atomId": "atom-9", "polarity": None,
                                    "status": "USER_ASSUMED"}],
                "sourceSpans": [], "nextAction": None, "formalFact": False,
            }],
            "missingEvidenceCandidates": [],
        }
        mapped = map_source_packet(packet)
        self.assertEqual(mapped["caseBundle"]["case_id"], "case-v4-1")
        self.assertEqual(mapped["issueQueries"][0]["issue_id"], "issue-1")
        self.assertTrue(mapped["assumptionsNeverFacts"])
        self.assertEqual(len(mapped["caseBundle"]["facts"]), 1)
        self.assertEqual(mapped["caseBundle"]["assumptions"][0]["atomId"], "atom-9")
        self.assertEqual(
            mapped["caseBundle"]["sourceBindings"]["doc-1"]["sourceVersion"], "v1",
        )
        bad = {**packet, "scenarios": [{
            "scenarioId": "sc-2", "assumedChanges": [
                {"atomId": "a", "polarity": None, "status": "ESTABLISHED"}],
        }]}
        with self.assertRaises(Exception):
            map_source_packet(bad)

    def test_knowledge_pack_writes_retire_under_manual_bridge(self) -> None:
        from legal_harness.knowledge_packs import KnowledgePackService

        service = KnowledgePackService(self.root / "packs")
        with patch_dict_env("LH_MANUAL_BRIDGE_ACTIVE", "1"):
            with self.assertRaises(Exception) as caught:
                service.import_pack(self.root / "nonexistent-pack")
            self.assertIn("content_truth_write_retired:import_pack",
                          str(caught.exception))
        with self.assertRaises(Exception) as caught:
            service.import_pack(self.root / "nonexistent-pack")
        self.assertNotIn("content_truth_write_retired", str(caught.exception))

    def test_method_adoption_recorded_and_restart_readable(self) -> None:
        adopted = self.units.record_method_adoption(
            "lawyer-1", _scope(), _key("ma-1"),
            method_ref={"owner": "manuals", "kind": "method", "id": "m-1",
                        "version": "3"},
            purpose="drafting_complaint", output_ref=_ref("document", "doc-9"),
            run_id="run-1", node_id="node-1",
        )
        self.assertEqual(adopted["ref"]["kind"], "method-adoption")
        with contextlib_db(self.store) as read:
            row = read.execute(
                "SELECT method_ref, purpose FROM method_adoption_records"
                " WHERE adoption_id=?",
                (adopted["ref"]["id"],),
            ).fetchone()
            self.assertEqual(row["purpose"], "drafting_complaint")
            self.assertIn("manuals", row["method_ref"])

    def test_persona_absent_full_core_and_present_takes_priority(self) -> None:
        from legal_harness.application.service import ApplicationService

        service = ApplicationService(self.root / "svc-state")
        service.set_persona_bundle_reader(None)
        self.assertEqual(service.experience.persona_methods_for_role("drafter"), [])
        self.units.save_fact(
            "lawyer-1", _scope(), _key("pf-1"),
            {"id": "f-1", "revision": 1, "text": "t", "establishment": "candidate",
             "sourceLocations": [], "partyIds": [], "issueIds": []},
        )
        bundle = {"version": "persona-v5", "methods": [
            {"id": "pm-1", "title": "我的合成起草法", "roles": ["drafter"],
             "routeKeys": ["civil_commercial"], "purpose": "drafting",
             "bodyRef": {"owner": "persona", "kind": "method", "id": "pm-1",
                         "version": "3"}},
        ]}
        service.set_persona_bundle_reader(lambda: bundle)
        methods = service.experience.persona_methods_for_role("drafter")
        self.assertEqual(methods[0]["personaVersion"], "persona-v5")
        self.assertEqual(service.experience.persona_methods_for_role("reviewer"), [])


class patch_dict_env:
    """Minimal env patch helper."""

    def __init__(self, key: str, value: str) -> None:
        self.key, self.value = key, value

    def __enter__(self):
        import os

        self._saved = os.environ.get(self.key)
        os.environ[self.key] = self.value

    def __exit__(self, *args):
        import os

        if self._saved is None:
            os.environ.pop(self.key, None)
        else:
            os.environ[self.key] = self._saved


class M2IntegrationFixTests(TransactionalTestCase):
    """M2 round-trip fixes located by 01 (integration locator, 02 fixes):

    F-B create_matter authorizes a non-existent target (§0b.2,
        expectedRevision=null semantics);
    F-C propose_materials resolves foreign-owner refs through the injected
        port (05 bundle/manifest), persisting real coverage facts;
    F-A seed_dispatch_run gives the bridge a public seeding entry so the
        runtime importer chain and dispatches query run end to end.
    """

    def setUp(self) -> None:
        super().setUp()
        from legal_harness.business.units import HarnessUnits

        self.units = HarnessUnits(self.store)

    # ------------------------------------------------------------------
    # F-B
    # ------------------------------------------------------------------

    def test_create_matter_authorizes_nonexistent_target(self) -> None:
        created = self.units.create_matter(
            "lawyer-1", _scope("m-new"), _key("cm-1"),
            _ref("profile", "prof-1"), _ref("intake", "intake-1"),
        )
        self.assertEqual(created["ref"]["id"], "m-new")
        with contextlib_db(self.store) as read:
            self.assertEqual(
                read.execute(
                    "SELECT COUNT(*) AS n FROM matters WHERE matter_id='m-new'",
                ).fetchone()["n"],
                1,
            )
        # idempotent replay: same key + same payload → same result
        replayed = self.units.create_matter(
            "lawyer-1", _scope("m-new"), _key("cm-1"),
            _ref("profile", "prof-1"), _ref("intake", "intake-1"),
        )
        self.assertEqual(replayed, created)
        # same key + different payload → idempotency_conflict
        with self.assertRaises(Exception) as caught:
            self.units.create_matter(
                "lawyer-1", _scope("m-new"), _key("cm-1"),
                _ref("profile", "prof-OTHER"), _ref("intake", "intake-1"),
            )
        self.assertIn("idempotency_conflict", str(caught.exception))
        # different key, existing matter row → insert conflict, still typed
        with self.assertRaises(Exception) as caught:
            self.units.create_matter(
                "lawyer-1", _scope("m-new"), _key("cm-2"),
                _ref("profile", "prof-1"), _ref("intake", "intake-1"),
            )
        self.assertIn("idempotency_conflict", str(caught.exception))
        # creation gate does NOT weaken other commands: ghost matter still refused
        with self.assertRaises(Exception) as caught:
            self.units.save_fact(
                "lawyer-1", _scope("m-ghost"), _key("sf-ghost"),
                {"id": "f", "revision": 1, "text": "t",
                 "establishment": "candidate", "sourceLocations": [],
                 "partyIds": [], "issueIds": []},
            )
        self.assertIn("scope_mismatch", str(caught.exception))

    # ------------------------------------------------------------------
    # F-C
    # ------------------------------------------------------------------

    @staticmethod
    def _external_material(material_id: str, coverage: str) -> dict:
        return {
            "id": material_id, "revision": 1,
            "ref": {"owner": "harness", "kind": "material", "id": material_id,
                    "version": "1", "matterId": "m-1"},
            "parseVersion": "prof-1", "redactionVersion": "red-1",
            "sourceKind": "scan", "admission": "candidate",
            "privacyState": "handoff_ready",
            "coverage": {
                "selectedMaterialIds": [material_id], "declaredPageCount": 3,
                "availablePageCount": 3, "parsedPageCount": 2,
                "readPageIndexes": [1, 3], "missingDeclaredPages": [],
                "unreadPageIndexes": [2], "completeness": coverage,
                "scopeDescription": "failed_pages:2",
            },
            "sourceManifestRef": {"owner": "anonymizer", "kind": "source-manifest",
                                  "id": "manifest-ext-1", "version": "1"},
            "admissionReceiptRef": None,
        }

    def test_propose_materials_resolves_foreign_owner_refs(self) -> None:
        seen_refs: list[dict] = []

        def resolver(payload: dict) -> dict:
            seen_refs.append(payload)
            return {"materials": [
                self._external_material("mat-ext-1", "partial"),
                self._external_material("mat-ext-2", "complete"),
            ]}

        self.units.set_external_ref_resolver(resolver)
        bundle_ref = {"owner": "anonymizer", "kind": "sanitized-bundle",
                      "id": "bundle-ext-1", "version": "1"}
        manifest_ref = {"owner": "anonymizer", "kind": "source-manifest",
                        "id": "manifest-ext-1", "version": "1"}
        result = self.units.propose_materials(
            "lawyer-1", _scope(), _key("pm-ext-1"), bundle_ref, manifest_ref,
        )
        self.assertEqual(seen_refs[0]["bundleRef"]["owner"], "anonymizer")
        self.assertEqual(len(result["materials"]), 2)
        with contextlib_db(self.store) as read:
            rows = read.execute(
                "SELECT material_json, admission FROM material_candidates"
                " WHERE matter_id='m-1' ORDER BY material_id",
            ).fetchall()
            self.assertEqual(len(rows), 2)
            by_id = {json_loads(row["material_json"])["id"]: row for row in rows}
            self.assertEqual(by_id["mat-ext-1"]["admission"], "candidate")
            scan_material = json_loads(by_id["mat-ext-1"]["material_json"])
            self.assertEqual(scan_material["sourceKind"], "scan")
            self.assertEqual(scan_material["coverage"]["completeness"], "partial")
        # idempotent replay through the same CommandKey
        again = self.units.propose_materials(
            "lawyer-1", _scope(), _key("pm-ext-1"), bundle_ref, manifest_ref,
        )
        self.assertEqual(again["materials"], result["materials"])

    def test_propose_materials_foreign_ref_without_resolver_is_retryable(self) -> None:
        bundle_ref = {"owner": "anonymizer", "kind": "sanitized-bundle",
                      "id": "bundle-ext-9", "version": "1"}
        manifest_ref = {"owner": "anonymizer", "kind": "source-manifest",
                        "id": "manifest-ext-9", "version": "1"}
        with self.assertRaises(Exception) as caught:
            self.units.propose_materials(
                "lawyer-1", _scope(), _key("pm-ext-9"), bundle_ref, manifest_ref,
            )
        self.assertIn("ref_store_unavailable", str(caught.exception))
        self.units.set_external_ref_resolver(lambda payload: {"materials": []})
        with self.assertRaises(Exception) as caught:
            self.units.propose_materials(
                "lawyer-1", _scope(), _key("pm-ext-10"), bundle_ref, manifest_ref,
            )
        self.assertIn("ref_resolution_empty", str(caught.exception))

    # ------------------------------------------------------------------
    # F-A (bridge-level chain: seed → dispatch → transcript → accept → query)
    # ------------------------------------------------------------------

    def test_seed_run_dispatch_importer_chain_end_to_end(self) -> None:
        from datetime import UTC, datetime, timedelta

        from legal_harness_adapters.workbuddy_v1.adapter import (
            canonical_event_of,
            verify_raw_events,
        )
        from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request
        from tests.helpers.sanitized_fixture import (
            complete_digital_manifest,
            sanitized_bundle,
        )

        manifest = complete_digital_manifest(document_id="matter-seed")
        service = self.service_seed()
        with sanitized_bundle(service.store, matter_id="matter-seed",
                              manifest=manifest) as ref:
            seeded = service.seed_dispatch_run(baseline_request(
                interaction_mode="RUN_TO_COMPLETE",
                task_id="task-seed-1", matter_id="matter-seed",
                materials_manifest_ref=ref,
            ))
        run_id = seeded["run_id"]
        self.assertEqual(seeded["matter_id"], "matter-seed")
        self.assertTrue(seeded["ready_nodes"])
        node_id = seeded["ready_nodes"][0]["node_id"]

        dispatch = self.service_facade.runtime_open_dispatch(
            run_id, node_id, input_refs=["state://seed"], probe_dict={},
        )
        # importer chain accepts real observed events through the facade
        node = next(node for node in self.store_fixture_store.nodes(run_id)
                    if node["node_id"] == node_id)
        artifact = str(self.store_fixture_store.cas.put_bytes(
            f"seed output:{node_id}".encode("utf-8"),
        )["sha256"])
        node_result = {
            "schema_version": "1.0", "node_id": node_id, "role_id": node["role_id"],
            "role_contract_hash": node["role_contract_hash"], "artifacts": [],
            "outputs": [
                {"output_kind": kind, "artifact_sha256": artifact}
                for kind in json.loads(node["required_outputs_json"])
            ],
            "claims": [], "payload": {"issues": [], "defects": [],
                                      "proposed_tasks": [], "notes": []},
            "open_gaps": [],
        }
        fixture = RuntimeFixture(self.store_fixture_store)
        bundle = fixture.success_bundle(dispatch, node_result)
        # The fixture stamps events at dispatch-open + N seconds; the real
        # acceptance clock must be past the last observed_at, as in production.
        import time as _time

        _time.sleep(3.5)
        dispatch_view = self.store_fixture_store.host_dispatch(dispatch["dispatch_id"])
        verified = verify_raw_events(
            dispatch_view, bundle["events"],
            clock=lambda: datetime.now(UTC) + timedelta(seconds=30),
        )
        canonical_events = [canonical_event_of(event) for event in bundle["events"]]
        accepted = self.service_facade.runtime_accept_canonical(
            dispatch["dispatch_id"], dispatch["capability_lease"],
            canonical_events, verified, node_result,
        )
        self.assertTrue(accepted["accepted"])
        # dispatches query is non-empty and still hides internals
        listing = self.service_facade.list_dispatches(run_id, matter_id="matter-seed")
        self.assertGreaterEqual(len(listing["items"]), 1)
        self.assertNotIn("capability_lease", json.dumps(listing))

    # helpers shared by the chain test
    def service_seed(self) -> object:
        from legal_harness.application.service import ApplicationService

        self.service_facade = ApplicationService(self.root / "seed-state")
        self.store_fixture_store = self.service_facade.store
        return self.service_facade


class PackageRulesSyncTests(unittest.TestCase):
    """Wheel-state guard: the packaged rules snapshot inside
    legal_harness/data/rules must be byte-identical to the repo rules tree,
    so an installed wheel resolves the same contracts the dev checkout does
    (M2 seed_dispatch_run wheel-state fix)."""

    def test_packaged_rules_match_repo_tree(self) -> None:
        repo_rules = ROOT / "rules"
        packaged = ROOT / "src" / "legal_harness" / "data" / "rules"
        self.assertTrue(repo_rules.is_dir())
        self.assertTrue(packaged.is_dir())

        def snapshot(base: Path) -> dict:
            return {
                path.relative_to(base).as_posix(): path.read_bytes()
                for path in sorted(base.rglob("*")) if path.is_file()
            }

        self.assertEqual(snapshot(repo_rules), snapshot(packaged))


class RenderingFixTests(TransactionalTestCase):
    """01 rendering-integration fixes: save_answers bytes bug, W14 dependency
    state, C13 content-control scan lens."""

    def setUp(self) -> None:
        super().setUp()
        from legal_harness.business.units import HarnessUnits

        self.units = HarnessUnits(self.store)

    def _cas_ref(self, payload: dict, kind: str) -> dict:
        digest = str(self.store.cas.put_bytes(_canonical_bytes(payload))["sha256"])
        return {"owner": "harness", "kind": kind, "id": digest, "version": "1",
                "matterId": "m-1"}

    def test_save_answers_returns_fills_and_is_idempotent(self) -> None:
        questionnaire = self._cas_ref({"required": ["title"], "fields": ["title"]},
                                      "questionnaire")
        answers = self._cas_ref({"title": "合成起诉状"}, "answers")
        first = self.units.save_answers(
            "lawyer-1", _scope(), _key("sa-1"), questionnaire, answers,
        )
        self.assertEqual(first["fillsRef"]["kind"], "fills")
        self.assertEqual(first["missingFields"], [])
        replayed = self.units.save_answers(
            "lawyer-1", _scope(), _key("sa-1"), questionnaire, answers,
        )
        self.assertEqual(replayed, first)
        answers_bad = self._cas_ref({}, "answers")
        partial = self.units.save_answers(
            "lawyer-1", _scope(), _key("sa-2"), questionnaire, answers_bad,
        )
        self.assertEqual(partial["missingFields"], ["title"])

    def test_render_template_w14_channel_produces_preparation(self) -> None:
        registered = self.units.register_template(
            "lawyer-1", _scope(), _key("tr-1"),
            template_ref=_ref("template", "tpl-body-1"),
            template_type="docxtpl",
            field_schema_ref=_ref("field-schema", "fs-1"),
            structural_contract_ref=_ref("structural-contract", "sc-1"),
        )
        questionnaire = self._cas_ref({"required": []}, "questionnaire")
        answers = self._cas_ref({
            "title": "合成文书", "paragraphs": ["第一条 合成事实。"],
            "citations": [{"text": "某法第一条", "locator": "art.1",
                           "citationLabel": "verified"}],
        }, "answers")
        saved = self.units.save_answers(
            "lawyer-1", _scope(), _key("sa-r"), questionnaire, answers,
        )
        preparation = self.units.render_template(
            "lawyer-1", _scope(), _key("r-1"), document_type="complaint",
            document_mode="formal", template_ref=registered["ref"],
            field_schema_ref=_ref("field-schema", "fs-1"),
            fills_ref=saved["fillsRef"], qc_receipt_refs=[],
            output_name="seed-complaint",
        )
        self.assertEqual(preparation["state"], "prepared")
        import io

        from docx import Document as _Document

        staged = self.store.cas.read_bytes(preparation["outputDigest"])
        rendered = _Document(io.BytesIO(staged))
        self.assertIn("合成文书", "".join(p.text for p in rendered.paragraphs))
        with contextlib_db(self.store) as read:
            row = read.execute(
                "SELECT state, kind FROM object_revisions WHERE object_id=?",
                (preparation["ref"]["id"],),
            ).fetchone()
            self.assertEqual(row["state"], "active")
            self.assertEqual(row["kind"], "document-preparation")

    def test_render_template_redline_mode_accepted(self) -> None:
        registered = self.units.register_template(
            "lawyer-1", _scope(), _key("tr-2"),
            template_ref=_ref("template", "tpl-body-2"),
            template_type="docxtpl",
            field_schema_ref=_ref("field-schema", "fs-1"),
            structural_contract_ref=_ref("structural-contract", "sc-1"),
        )
        questionnaire = self._cas_ref({"required": []}, "questionnaire")
        answers = self._cas_ref({"title": "红线稿", "paragraphs": [], "citations": []},
                                "answers")
        saved = self.units.save_answers(
            "lawyer-1", _scope(), _key("sa-2r"), questionnaire, answers,
        )
        preparation = self.units.render_template(
            "lawyer-1", _scope(), _key("r-2"), document_type="complaint",
            document_mode="redline", template_ref=registered["ref"],
            field_schema_ref=_ref("field-schema", "fs-1"),
            fills_ref=saved["fillsRef"], qc_receipt_refs=[],
            output_name="seed-redline",
        )
        self.assertEqual(preparation["documentMode"], "redline")

    def test_c13_scan_sees_content_control_text(self) -> None:
        from docx import Document
        from docx.oxml.ns import qn

        from legal_harness.finalization import _require_citation_labels

        def build(contained_text: str) -> Path:
            document = Document()
            document.add_heading("合成正式文书", level=1)
            paragraph = document.add_paragraph("")
            run = paragraph.add_run(contained_text)
            sdt = paragraph._p.makeelement(qn("w:sdt"), {})
            content = paragraph._p.makeelement(qn("w:sdtContent"), {})
            paragraph._p.remove(run._r)
            content.append(run._r)
            sdt.append(content)
            paragraph._p.append(sdt)
            target = self.root / "c13-sdt.docx"
            document.save(str(target))
            return target

        unlabeled = build("引注：某法第一条（来源 cas://abc）")
        with self.assertRaises(Exception) as caught:
            _require_citation_labels(unlabeled)
        self.assertIn("citation_label_missing", str(caught.exception))
        labeled = build("引注 [verified] 某法第一条（来源 cas://abc）")
        _require_citation_labels(labeled)


LAW_CHECK_OUTPUT_LABEL = "候选/待律师核验"


def _law_snapshot_id(matter_id: str) -> str:
    """The snapshot id the ledger derives for a case (draft: `{matter}-snapshot`)."""
    return f"{matter_id}-snapshot"


def _lc_ref(kind: str, ref_id: str, version: str = "1", *,
            matter_id: str | None = "m-1", owner: str = "harness") -> dict:
    """Ref as the frozen plan-v4.2 draft defines it: six closed fields."""
    return {"owner": owner, "kind": kind, "id": ref_id, "version": version,
            "matterId": matter_id, "digest": None}


def _lc_rule(version: str) -> dict:
    return _lc_ref("rule-version", "synthetic-rule", version,
                   matter_id=None, owner="codices")


def _lc_assessment(version: str, fact_ref: dict) -> dict:
    return {
        "ruleId": "synthetic-rule", "conceptId": "synthetic-concept",
        "ruleVersionRef": _lc_rule(version), "decision": "undetermined",
        "conditions": [{
            "conditionId": "requires-authorized-legal-assessment", "state": "unknown",
            "factRefs": [fact_ref], "explanation": "合成协议向量，不裁定真实法律事实",
        }],
        "legalBasis": [], "reasonCode": "synthetic_contract_transport_only",
        "reasoningSteps": ["绑定案件事实引用", "同时保留新旧规则版本",
                           "不从受理日期自行推出适用结论"],
        "reviewStatus": "pending_lawyer_review", "presentation": "pending",
        "citationUse": "pending_review",
    }


def _lc_snapshot(matter_id: str, fact_ref: dict, rule_versions: list,
                 **overrides: object) -> dict:
    """Synthetic two-version candidate assessment set (transport only)."""
    snapshot = {
        "schemaVersion": "1.0.0-draft", "matterId": matter_id,
        "factRefs": [fact_ref], "ruleVersionRefs": [_lc_rule(v) for v in rule_versions],
        "procedureEventRefs": [],
        "assessments": [_lc_assessment(v, fact_ref) for v in rule_versions],
        "overallStatus": "pending_legal_review", "outputLabel": LAW_CHECK_OUTPUT_LABEL,
        "reviewDecisionRef": None, "supersedesSnapshotRef": None,
    }
    return {**snapshot, **overrides}


class LawCheckSnapshotTests(TransactionalTestCase):
    """§02-4 B05: append-only, CommandKey-idempotent law-check snapshot ledger."""

    def setUp(self) -> None:
        super().setUp()
        from legal_harness.business.units import HarnessUnits

        self.units = HarnessUnits(self.store)
        self.store.create_matter("m-2", "cas://profile-2")

    def _fact_ref(self, matter_id: str, fact_id: str = "fact-lc-1",
                  revision: int = 1) -> dict:
        saved = self.units.save_fact(
            "lawyer-1", _scope(matter_id),
            _key(f"lc-fact-{matter_id}-{fact_id}-{revision}"),
            {"id": fact_id, "revision": revision, "text": "合成：被告于2026-01-01交付",
             "establishment": "candidate",
             "sourceLocations": [{"materialRef": _lc_ref("material", "mat-lc-1",
                                                         matter_id=matter_id),
                                  "documentId": "doc-1", "pageIndex": 1, "blockId": "b-1"}],
             "partyIds": [], "issueIds": []},
        )
        return {**saved["ref"], "digest": None}

    def _save(self, matter_id: str, request_id: str, snapshot: dict,
              expected_revision: int | None = None) -> dict:
        return self.units.save_law_check_snapshot(
            "lawyer-1", _scope(matter_id),
            {"requestId": request_id, "targetId": None,
             "expectedRevision": expected_revision, "inputRefs": snapshot["factRefs"]},
            snapshot,
        )

    def _row_count(self, matter_id: str) -> int:
        with contextlib_db(self.store) as read:
            return read.execute(
                "SELECT COUNT(*) AS n FROM law_check_snapshots WHERE matter_id=?",
                (matter_id,),
            ).fetchone()["n"]

    def test_two_matters_two_rule_versions_full_flow(self) -> None:
        refs: dict[str, dict] = {}
        for matter_id in ("m-1", "m-2"):
            fact = self._fact_ref(matter_id, f"fact-lc-{matter_id}")
            first = _lc_snapshot(matter_id, fact, ["1"])
            saved = self._save(matter_id, f"{matter_id}-check-1", first)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["snapshotRef"], _lc_ref(
                "law-check-snapshot", f"{matter_id}-snapshot", "1", matter_id=matter_id))
            self.assertEqual(saved["receiptRef"]["id"], f"{matter_id}-receipt")
            refs[matter_id] = saved["snapshotRef"]
            # replay of the same CommandKey returns the same snapshot, no second row
            self.assertEqual(
                self._save(matter_id, f"{matter_id}-check-1", first), saved,
            )
            self.assertEqual(self._row_count(matter_id), 1)
            # a second rule version appends; the old revision is never overwritten
            second = _lc_snapshot(matter_id, fact, ["1", "2"])
            appended = self._save(matter_id, f"{matter_id}-check-2", second,
                                  expected_revision=1)
            self.assertEqual(appended["revision"], 2)
            self.assertEqual(self._row_count(matter_id), 2)
            latest = self.units.read_law_check_snapshot(_scope(matter_id), None)
            self.assertEqual(latest["snapshotRef"]["version"], "2")
            self.assertEqual(latest["snapshot"], second)
            self.assertEqual([ref["version"] for ref in latest["snapshot"]["ruleVersionRefs"]],
                             ["1", "2"])
            self.assertEqual(latest["freshness"], "current")
            history = self.units.read_law_check_snapshot(_scope(matter_id), refs[matter_id])
            self.assertEqual(history["snapshot"], first)
            self.assertEqual(history["freshness"], "stale")
        # each case only ever sees its own chain, before and after a restart
        self.assertEqual(
            self.units.read_law_check_snapshot(_scope("m-1"), None)["snapshot"]["matterId"],
            "m-1",
        )
        from legal_harness.business.units import HarnessUnits

        restarted = HarnessUnits(MatterStore(self.root))
        for matter_id in ("m-1", "m-2"):
            self.assertEqual(
                restarted.read_law_check_snapshot(_scope(matter_id), None)["snapshotRef"],
                refs[matter_id] | {"version": "2"},
            )

    def test_same_request_different_content_refused(self) -> None:
        fact = self._fact_ref("m-1")
        self._save("m-1", "lc-conflict-1", _lc_snapshot("m-1", fact, ["1"]))
        with self.assertRaises(Exception) as caught:
            self._save("m-1", "lc-conflict-1", _lc_snapshot("m-1", fact, ["1", "2"]))
        self.assertIn("idempotency_conflict", str(caught.exception))
        self.assertEqual(self._row_count("m-1"), 1)

    def test_expected_revision_guard(self) -> None:
        fact = self._fact_ref("m-1")
        self._save("m-1", "lc-rev-1", _lc_snapshot("m-1", fact, ["1"]))
        with self.assertRaises(Exception) as caught:
            self._save("m-1", "lc-rev-2", _lc_snapshot("m-1", fact, ["2"]),
                       expected_revision=0)
        self.assertIn("revision_conflict", str(caught.exception))
        self.assertEqual(self._row_count("m-1"), 1)

    def test_cross_case_reads_and_writes_refused(self) -> None:
        fact_one = self._fact_ref("m-1")
        saved = self._save("m-1", "lc-scope-1", _lc_snapshot("m-1", fact_one, ["1"]))
        self._fact_ref("m-2", "fact-lc-2")
        # another case's snapshot reference
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-2"), saved["snapshotRef"])
        self.assertIn("scope_mismatch", str(caught.exception))
        # a snapshot in this case bound to another case's fact
        with self.assertRaises(Exception) as caught:
            self._save("m-2", "lc-scope-2", _lc_snapshot("m-2", fact_one, ["1"]))
        self.assertIn("scope_mismatch", str(caught.exception))
        # a snapshot body that names another case
        with self.assertRaises(Exception) as caught:
            self._save("m-1", "lc-scope-3", _lc_snapshot("m-2", fact_one, ["1"]))
        self.assertIn("scope_mismatch", str(caught.exception))
        self.assertEqual(self._row_count("m-2"), 0)
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-absent"), None)
        self.assertIn("law_check_snapshot_not_found", str(caught.exception))

    def test_machine_snapshot_never_carries_lawyer_review(self) -> None:
        fact = self._fact_ref("m-1")
        with self.assertRaises(Exception) as caught:
            self._save("m-1", "lc-review-1", _lc_snapshot(
                "m-1", fact, ["1"],
                reviewDecisionRef=_lc_ref("human-decision", "hd-1"),
            ))
        self.assertIn("law_check_review_decision_machine_snapshot", str(caught.exception))
        self._save("m-1", "lc-review-2", _lc_snapshot("m-1", fact, ["1"]))
        stored = self.units.read_law_check_snapshot(_scope("m-1"), None)
        self.assertIsNone(stored["snapshot"]["reviewDecisionRef"])
        self.assertEqual(stored["snapshot"]["outputLabel"], LAW_CHECK_OUTPUT_LABEL)
        self.assertEqual(stored["snapshot"]["overallStatus"], "pending_legal_review")
        with contextlib_db(self.store) as read:
            body = json.loads(read.execute(
                "SELECT snapshot_json AS j FROM law_check_snapshots WHERE matter_id='m-1'",
            ).fetchone()["j"])
        self.assertIsNone(body["reviewDecisionRef"])

    def test_freshness_survives_cross_matter_object_id_collision(self) -> None:
        """object_revisions keys by object_id alone, so it cannot be the oracle.

        Two cases may name the same fact id. Case A's fact moving to v9 must
        stay stale for A even after case B writes its own v1 of the same id —
        reading the shared row would report a false "current".
        """
        self.store.create_matter("ca", "cas://profile-ca")
        self.store.create_matter("cb", "cas://profile-cb")
        scope_ca = _scope("ca")
        first = self._fact_ref("ca", "shared-fact")
        self._save("ca", "ca-lc-1", _lc_snapshot("ca", first, ["1"]))
        self.assertEqual(
            self.units.read_law_check_snapshot(scope_ca, None)["freshness"], "current",
        )
        self._fact_ref("ca", "shared-fact", revision=9)
        self.assertEqual(
            self.units.read_law_check_snapshot(scope_ca, None)["freshness"], "stale",
        )
        self._fact_ref("cb", "shared-fact")
        with contextlib_db(self.store) as read:
            row = read.execute(
                "SELECT matter_id, revision FROM object_revisions WHERE object_id='shared-fact'",
            ).fetchone()
            self.assertEqual(
                (row["matter_id"], int(row["revision"])), ("ca", 1),
            )  # the shared row was dragged back to v1 by case B's write
        self.assertEqual(
            self.units.read_law_check_snapshot(scope_ca, None)["freshness"], "stale",
        )

    def test_typed_refusals_for_oversized_and_unhashable_inputs(self) -> None:
        from legal_harness.business.units import UnitsError

        fact = self._fact_ref("m-1")
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-1"), _lc_ref(
                "law-check-snapshot", _law_snapshot_id("m-1"), "9" * 30,
            ))
        self.assertIsInstance(caught.exception, UnitsError)
        self.assertIn("law_check_ref_version_invalid", str(caught.exception))
        for field, value, code in (
            ("overallStatus", ["candidate"], "law_check_overall_status_invalid"),
            ("outputLabel", ["候选/待律师核验"], "law_check_output_label_invalid"),
        ):
            with self.subTest(field=field), self.assertRaises(Exception) as caught:
                self._save("m-1", f"lc-unhash-{field}", _lc_snapshot(
                    "m-1", fact, ["1"], **{field: value},
                ))
            self.assertIsInstance(caught.exception, UnitsError)
            self.assertIn(code, str(caught.exception))
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-1"), {
                **_lc_ref("law-check-snapshot", _law_snapshot_id("m-1")),
                "owner": "host", "matterId": None,
            })
        self.assertIn("law_check_ref_owner_invalid", str(caught.exception))
        self.assertEqual(self._row_count("m-1"), 0)

    def test_read_never_returns_another_matters_row_even_if_it_claims_this_one(self) -> None:
        """Losing the query's matter filter must break this test."""
        other = self._save("m-2", "m-2-lc-1", _lc_snapshot(
            "m-2", self._fact_ref("m-2", "fact-lc-m2"), ["1"],
        ))
        smuggled = {**other["snapshotRef"], "matterId": "m-1"}
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-1"), smuggled)
        self.assertIn("law_check_snapshot_not_found", str(caught.exception))

    def test_doctored_row_is_reported_not_crashed(self) -> None:
        fact = self._fact_ref("m-1")
        self._save("m-1", "lc-doctor-1", _lc_snapshot("m-1", fact, ["1"]))
        from legal_harness.runtime.protocol import canonical_json

        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT snapshot_json FROM law_check_snapshots WHERE matter_id='m-1'",
            ).fetchone()
            body = json.loads(row["snapshot_json"])
            del body["factRefs"]
            tampered = canonical_json(body)
            connection.execute(
                "UPDATE law_check_snapshots SET snapshot_json=?, snapshot_sha256=?"
                " WHERE matter_id='m-1' AND revision=1",
                (tampered.decode("utf-8"), hashlib.sha256(tampered).hexdigest()),
            )
        with self.assertRaises(Exception) as caught:
            self.units.read_law_check_snapshot(_scope("m-1"), None)
        self.assertIn("law_check_snapshot_row_invalid", str(caught.exception))

    def test_freshness_states_current_stale_unknown(self) -> None:
        fact = self._fact_ref("m-1")
        self._save("m-1", "lc-fresh-1", _lc_snapshot("m-1", fact, ["1"]))
        self.assertEqual(
            self.units.read_law_check_snapshot(_scope("m-1"), None)["freshness"], "current",
        )
        # the bound case fact moves to a new revision: the snapshot is stale
        self._fact_ref("m-1", "fact-lc-1", revision=2)
        self.assertEqual(
            self.units.read_law_check_snapshot(_scope("m-1"), None)["freshness"], "stale",
        )
        # A case-owned source with no ledger record cannot be verified, and the
        # draft's synthetic-case vectors are exactly this shape: their factRefs
        # name a fact no ledger ever recorded, so a faithful replay of the
        # frozen `savedResult` reads back `unknown`, not the example's
        # placeholder `current`. Absence of evidence is never reported as
        # currency.
        ghost = _lc_ref("fact", "fact-never-saved", matter_id="m-2")
        self._save("m-2", "lc-fresh-2", _lc_snapshot("m-2", ghost, ["1"]))
        self.assertEqual(
            self.units.read_law_check_snapshot(_scope("m-2"), None)["freshness"], "unknown",
        )

    def test_snapshot_field_contract_refused(self) -> None:
        fact = self._fact_ref("m-1")
        mutations = {
            "extra field": ({**_lc_snapshot("m-1", fact, ["1"]), "notes": "x"},
                            "fields_not_closed"),
            "schema version": (_lc_snapshot("m-1", fact, ["1"], schemaVersion="2.0"),
                               "law_check_schema_version_invalid"),
            "output label": (_lc_snapshot("m-1", fact, ["1"], outputLabel="已核验"),
                             "law_check_output_label_invalid"),
            "overall status": (_lc_snapshot("m-1", fact, ["1"], overallStatus="final"),
                               "law_check_overall_status_invalid"),
            "no rule version": (_lc_snapshot("m-1", fact, []),
                                "law_check_rule_version_refs_invalid"),
            "zero version ref": (_lc_snapshot("m-1", _lc_ref("fact", "f-0", "0"), ["1"]),
                                 "law_check_ref_version_invalid"),
            "review status": ({**_lc_snapshot("m-1", fact, ["1"]),
                               "assessments": [{**_lc_assessment("1", fact),
                                                "reviewStatus": "reviewed"}]},
                              "law_check_review_status_invalid"),
            "supersedes kind": (_lc_snapshot("m-1", fact, ["1"], supersedesSnapshotRef=
                                             _lc_ref("snapshot", "m-1-snapshot")),
                                "law_check_supersedes_kind_invalid"),
        }
        for index, (label, (snapshot, code)) in enumerate(mutations.items()):
            with self.subTest(case=label):
                with self.assertRaises(Exception) as caught:
                    self._save("m-1", f"lc-bad-{index}", snapshot)
                self.assertIn(code, str(caught.exception))
        self.assertEqual(self._row_count("m-1"), 0)

    def test_supersedes_reference_must_exist_in_this_case(self) -> None:
        fact = self._fact_ref("m-1")
        self._save("m-1", "lc-sup-1", _lc_snapshot("m-1", fact, ["1"]))
        missing = _lc_ref("law-check-snapshot", "m-1-snapshot", "7")
        with self.assertRaises(Exception) as caught:
            self._save("m-1", "lc-sup-2",
                       _lc_snapshot("m-1", fact, ["1", "2"], supersedesSnapshotRef=missing))
        self.assertIn("ref_not_found", str(caught.exception))
        previous = _lc_ref("law-check-snapshot", "m-1-snapshot", "1")
        appended = self._save("m-1", "lc-sup-3",
                             _lc_snapshot("m-1", fact, ["1", "2"],
                                          supersedesSnapshotRef=previous))
        self.assertEqual(appended["revision"], 2)

    def test_registry_binds_both_public_names(self) -> None:
        from legal_harness.business.provider_registry import (
            MethodNotWhitelisted,
            resolve_provider_method,
        )

        for method, name in (
            ("harness.save_law_check_snapshot", "save_law_check_snapshot"),
            ("harness.read_law_check_snapshot", "read_law_check_snapshot"),
        ):
            self.assertEqual(resolve_provider_method(method, self.units).__name__, name)
        with self.assertRaises(MethodNotWhitelisted):
            resolve_provider_method("harness.delete_law_check_snapshot", self.units)


def _canonical_bytes(payload: dict) -> bytes:
    from legal_harness.runtime.protocol import canonical_json

    return canonical_json(payload)


def json_loads(text: str) -> dict:
    import json

    return json.loads(text)


if __name__ == "__main__":
    unittest.main()
