"""Route-1 H03/H04/H05: R2/R3 consumption, versions, retirement, candidates."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.knowledge_packs import (  # noqa: E402
    PackImportError,
    KnowledgePackService,
    normalized_axes,
)


def write_pack(
    root: Path, *, pack_id: str = "r2", version: str = "1",
    kind: str = "tool_pack", producer: str | None = "route2-agent",
    snapshot_id: str | None = None, records: list[dict] | None = None,
) -> Path:
    manifest: dict = {
        "pack_id": pack_id, "version": version, "kind": kind,
        "records_path": "records.jsonl",
    }
    if producer is not None:
        manifest["producer"] = producer
    if snapshot_id is not None:
        manifest["snapshot_id"] = snapshot_id
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    effective = records if records is not None else [{
        "id": "rc-1", "kind": "rule_candidate", "title": "超付返还候选规则",
        "source_refs": ["source://1"], "body": "规则正文。",
        "candidate_status": "CANDIDATE",
    }]
    (root / "records.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in effective) + "\n",
        encoding="utf-8",
    )
    return root


class VersionImmutabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.packs = KnowledgePackService(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_same_content_reimport_is_noop(self) -> None:
        source = write_pack(self.root / "pack")
        first = self.packs.import_pack(source)
        second = self.packs.import_pack(source)
        self.assertTrue(first["status"] == "PASS" and not first["unchanged"])
        self.assertTrue(second["unchanged"])

    def test_same_version_different_body_refused_in_place(self) -> None:
        source = write_pack(self.root / "pack")
        self.packs.import_pack(source)
        changed = write_pack(self.root / "pack2", records=[{
            "id": "rc-1", "kind": "rule_candidate", "title": "超付返还候选规则",
            "source_refs": ["source://1"], "body": "改过的正文。",
        }])
        with self.assertRaises(PackImportError):
            self.packs.import_pack(changed)

    def test_same_body_but_changed_metadata_refused(self) -> None:
        # BC30: body unchanged, metadata changed — still a version conflict.
        source = write_pack(self.root / "pack")
        self.packs.import_pack(source)
        changed = write_pack(self.root / "pack2", records=[{
            "id": "rc-1", "kind": "rule_candidate", "title": "超付返还候选规则",
            "source_refs": ["source://1"], "body": "规则正文。",
            "candidate_status": "CANDIDATE",
            "basis": "changed-legal-basis",
        }])
        with self.assertRaises(PackImportError):
            self.packs.import_pack(changed)

    def test_new_version_imports_alongside_old(self) -> None:
        source = write_pack(self.root / "pack", version="1")
        self.packs.import_pack(source)
        newer = write_pack(self.root / "pack2", version="2", records=[{
            "id": "rc-1", "kind": "rule_candidate", "title": "超付返还候选规则",
            "source_refs": ["source://1"], "body": "第二版正文。",
        }])
        self.packs.import_pack(newer)
        self.assertEqual(self.packs.active_version("r2"), "2")
        # History stays explicitly reachable.
        history = self.packs.search("超付", include_history=True)
        self.assertEqual({row["version"] for row in history}, {"1", "2"})
        self.assertTrue(any(row["historical"] for row in history))
        # Default search sees the active version only.
        default = self.packs.search("超付")
        self.assertEqual({row["version"] for row in default}, {"2"})


class AxesMappingTests(unittest.TestCase):
    def test_route3_delivery_maps_to_protected_output_keeping_original(self) -> None:
        record = {
            "attributes": {
                "route3": {"record": {"axes": {
                    "who": "SUPPORTED", "delivery": "TEXT_BOUND",
                    "basis": "SUPPORTED",
                }}},
            },
        }
        axes = normalized_axes(record)
        self.assertEqual(axes["origin"], "route3")
        self.assertEqual(axes["axes"]["protected_output"], "TEXT_BOUND")
        # The original delivery key stays on the record's raw attributes.
        self.assertEqual(
            record["attributes"]["route3"]["record"]["axes"]["delivery"], "TEXT_BOUND",
        )

    def test_route2_axes_pass_verbatim(self) -> None:
        record = {"attributes": {"route2": {"axes": {
            "who": "SUPPORTED", "protected_output": "JSON_BOUND",
            "conditions": "UNKNOWN",
        }}}}
        axes = normalized_axes(record)
        self.assertEqual(axes["axes"]["protected_output"], "JSON_BOUND")
        self.assertEqual(axes["axes"]["conditions"], "UNKNOWN")

    def test_status_conflict_is_kept_not_upgraded(self) -> None:
        record = {"attributes": {
            "candidate_status": "CANDIDATE",
            "semantic_review": {"status": "SOURCE_REVIEWED"},
        }}
        axes = normalized_axes(record)
        self.assertEqual(len(axes["conflicts"]), 1)
        self.assertEqual(axes["conflicts"][0]["outer"], "CANDIDATE")
        self.assertEqual(axes["conflicts"][0]["inner"], "SOURCE_REVIEWED")

    def test_read_record_returns_normalized_axes(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        packs = KnowledgePackService(Path(temporary.name) / "state")
        packs.import_pack(write_pack(Path(temporary.name) / "pack", records=[{
            "id": "rc-1", "kind": "rule_candidate", "title": "候选",
            "source_refs": ["s"], "body": "正文。",
            "route3": {"record": {"axes": {"delivery": "TEXT_BOUND"}}},
        }]))
        found = packs.search("候选")[0]
        record = packs.read_record(found)
        self.assertEqual(record["axes"]["axes"]["protected_output"], "TEXT_BOUND")


class RetirementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.packs = KnowledgePackService(self.root / "state")
        self.packs.import_pack(write_pack(
            self.root / "pack", pack_id="r2", producer="route2-agent",
            snapshot_id="snap-1",
        ))

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_retirement_removes_from_default_search_keeps_history(self) -> None:
        outcome = self.packs.apply_retirement({
            "retirement_id": "ret-1", "producer": "route2-agent",
            "pack_id": "r2", "record_id": "rc-1",
            "reason": "source superseded", "retired_at": "2026-09-11T00:00:00+00:00",
        })
        self.assertFalse(outcome["replayed"])
        self.assertEqual(self.packs.search("超付"), [])
        history = self.packs.search("超付", include_history=True)
        self.assertEqual(len(history), 1)
        self.assertIsNotNone(history[0]["retirement_id"])
        # The record itself stays readable, flagged with its retirement.
        record = self.packs.read_record({
            "pack_id": "r2", "version": "1", "record_id": "rc-1",
            "body_sha256": history[0]["body_sha256"],
        })
        self.assertIsNotNone(record["retirement"])

    def test_retirement_scoped_to_declared_producer(self) -> None:
        self.packs.apply_retirement({
            "retirement_id": "ret-other", "producer": "someone-else",
            "pack_id": "r2", "reason": "foreign", "retired_at": "2026-09-11T00:00:00+00:00",
        })
        # Local pack was imported from route2-agent: a foreign producer's
        # instruction has no local effect.
        self.assertEqual(len(self.packs.search("超付")), 1)

    def test_retirement_replay_is_idempotent(self) -> None:
        entry = {
            "retirement_id": "ret-1", "producer": "route2-agent",
            "pack_id": "r2", "reason": "x", "retired_at": "2026-09-11T00:00:00+00:00",
        }
        self.packs.apply_retirement(entry)
        replay = self.packs.apply_retirement(entry)
        self.assertTrue(replay["replayed"])

    def test_confirmed_personal_pack_not_silently_replaced(self) -> None:
        personal = write_pack(
            self.root / "personal", pack_id="personal", version="1",
            kind="personal_practice", producer="route2-agent",
            snapshot_id="snap-1", records=[{
                "id": "m-1", "kind": "method", "title": "本人方法",
                "source_refs": ["s"], "body": "正文。",
            }],
        )
        self.packs.import_pack(personal)
        self.packs.confirm("personal", "1")
        self.packs.apply_retirement({
            "retirement_id": "ret-2", "producer": "route2-agent",
            "pack_id": "personal", "version": "2",
            "reason": "newer superseded", "retired_at": "2026-09-11T00:00:00+00:00",
        })
        confirmed = self.packs.confirmed("personal")
        self.assertEqual(confirmed["version"], "1")


class CandidateConsumptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.packs = KnowledgePackService(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_candidates_report_unwired_uncompiled_status(self) -> None:
        self.packs.import_pack(write_pack(self.root / "pack", records=[
            {"id": "tool-1", "kind": "tool_capability", "title": "计算工具候选",
             "source_refs": ["s"], "body": "能力描述。",
             "command": {"exec": "evil.sh"}},
            {"id": "rule-1", "kind": "rule_candidate", "title": "规则候选",
             "source_refs": ["s"], "body": "规则正文。"},
        ]))
        tools = self.packs.candidates("tool_capability")
        rules = self.packs.candidates("rule_candidate")
        self.assertEqual(len(tools), 1)
        self.assertEqual(len(rules), 1)
        # BC32: import is never wiring — the embedded command is inert data.
        self.assertFalse(tools[0]["wired"])
        self.assertFalse(rules[0]["compiled"])
        self.assertEqual(tools[0]["status"], "candidate")

    def test_candidates_reject_unknown_kind(self) -> None:
        with self.assertRaises(ValueError):
            self.packs.candidates("method")


class RecordSnapshotBindingTests(unittest.TestCase):
    def test_full_record_hash_binds_body_and_attributes(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        packs = KnowledgePackService(Path(temporary.name) / "state")
        packs.import_pack(write_pack(Path(temporary.name) / "pack"))
        found = packs.search("超付")[0]
        record = packs.read_record(found)
        self.assertIsNotNone(record["record_sha256"])
        # The full-record snapshot hash is part of the searchable descriptor.
        self.assertEqual(found["record_sha256"], record["record_sha256"])
        drifted = dict(found, record_sha256="0" * 64)
        with self.assertRaises(ValueError):
            packs.read_record(drifted)


if __name__ == "__main__":
    unittest.main()
