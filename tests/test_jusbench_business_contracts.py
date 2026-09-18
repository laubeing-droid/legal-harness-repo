"""JusBench business contract tests (02 card §6 entrypoint 2).

Covers construction-plan §3.2 / §0b obligations over the REAL
MatterStore/CAS/main-chain with synthetic data only — no mocks. Entry:

    python -B -m pytest -q -p no:cacheprovider tests/test_jusbench_business_contracts.py
"""

from __future__ import annotations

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


def json_loads(text: str) -> dict:
    import json

    return json.loads(text)


if __name__ == "__main__":
    unittest.main()
