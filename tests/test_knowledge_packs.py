"""SPLIT-LOCAL-3 §5: distilled-pack import, dedup, confirmation, retrieval."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.knowledge_packs import KnowledgePackService, PackImportError  # noqa: E402


def make_pack(
    root: Path, *, pack_id: str = "pack-1", version: str = "1", kind: str = "personal_practice",
    records: list[dict] | None = None, extra_manifest: dict | None = None,
) -> Path:
    records = records if records is not None else [{
        "id": "m-1", "kind": "method", "title": "民间借贷利率核查方法",
        "source_refs": ["本人2025年办案复盘"], "body": "先核对借据与流水，再核对利率主张。",
        "route_keys": ["civil_commercial"],
    }]
    manifest = {
        "pack_id": pack_id, "version": version, "kind": kind,
        "records_path": "records.jsonl", **(extra_manifest or {}),
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (root / "records.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    return root


class PackImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.service = KnowledgePackService(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_directory_import_dedup_and_read_back(self) -> None:
        pack = make_pack(self.root / "source")
        report = self.service.import_pack(pack)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["record_count"], 1)
        self.assertEqual(report["skipped"], [])
        # Re-import of identical content changes nothing and copies nothing.
        again = self.service.import_pack(pack)
        self.assertTrue(again["unchanged"])
        found = self.service.search("利率核查")
        self.assertEqual(len(found), 1)
        read = self.service.read_record({
            "pack_id": "pack-1", "version": "1",
            "record_id": "m-1", "body_sha256": found[0]["body_sha256"],
        })
        self.assertEqual(read["status"], "PASS")
        self.assertIn("先核对借据与流水", read["body"])
        drifted = dict(found[0], body_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "record_body_hash_drift"):
            self.service.read_record(drifted)

    def test_zip_import_with_body_path_and_legacy_field_mapping(self) -> None:
        source = self.root / "zipped"
        make_pack(source, pack_id="legacy", version="2", kind="shared_method", records=[{
            "id": "p-1", "kind": "experience_method", "title": "庭审发纲顺序",
            "source_refs": ["复盘记录#12"],
            "body_path": "bodies/经验.md", "route_keys": [],
        }])
        (source / "bodies").mkdir()
        (source / "bodies/经验.md").write_text("# 发纲\n按争点顺序发问。", encoding="utf-8")
        archive_path = self.root / "legacy.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            for path in sorted(source.rglob("*")):
                archive.write(path, path.relative_to(source).as_posix())
        report = self.service.import_pack(archive_path)
        self.assertEqual(report["status"], "PASS")
        found = self.service.search("发纲", kind="method")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["pack_id"], "legacy")
        read = self.service.read_record(found[0])
        self.assertEqual(read["kind"], "method")
        self.assertEqual(read["original_kind"], "experience_method")

    def test_bad_records_are_skipped_not_fatal(self) -> None:
        pack = make_pack(self.root / "mixed", records=[
            {"id": "ok-1", "kind": "source_note", "title": "法源说明",
             "source_refs": ["s"], "body": "内容"},
            {"id": "bad-1", "kind": "method", "title": "缺正文",
             "source_refs": ["s"]},
            {"id": "bad-2", "kind": "unknown_kind", "title": "未知类型",
             "source_refs": ["s"], "body": "内容"},
            "not-a-json-line",
        ])
        report = self.service.import_pack(pack)
        self.assertEqual(report["record_count"], 1)
        self.assertEqual(len(report["skipped"]), 3)

    def test_zip_path_escape_refused(self) -> None:
        archive_path = self.root / "evil.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("../escape.txt", "payload")
        with self.assertRaisesRegex(PackImportError, "archive_member"):
            self.service.import_pack(archive_path)

    def test_whole_pack_confirmation_replaces_only_on_new_statement(self) -> None:
        pack_v1 = make_pack(self.root / "v1", version="1")
        pack_v2 = make_pack(self.root / "v2", version="2", records=[{
            "id": "m-2", "kind": "method", "title": "新版方法",
            "source_refs": ["s"], "body": "新正文。",
        }])
        self.service.import_pack(pack_v1)
        self.service.import_pack(pack_v2)
        self.assertIsNone(self.service.confirmed("pack-1"))
        confirmation = self.service.confirm("pack-1", "1")
        self.assertEqual(confirmation["status"], "ACCEPTED")
        # The newer import never silently replaced the confirmed version.
        self.assertEqual(self.service.confirmed("pack-1")["version"], "1")
        self.service.confirm("pack-1", "2", user_statement="就用这一版")
        self.assertEqual(self.service.confirmed("pack-1")["version"], "2")

    def test_rule_and_tool_candidates_keep_distinct_identity(self) -> None:
        pack = make_pack(self.root / "candidates", records=[
            {"id": "r-1", "kind": "rule_candidate", "title": "诉讼时效起算规则候选",
             "source_refs": ["s"], "body": "从知道或应当知道之日起算。"},
            {"id": "t-1", "kind": "tool_capability", "title": "裁判文书抓取工具候选",
             "source_refs": ["s"], "body": "候选，尚未接线。"},
        ])
        self.service.import_pack(pack)
        rules = self.service.search("时效", kind="rule_candidate")
        tools = self.service.search("文书抓取", kind="tool_capability")
        self.assertEqual(len(rules), 1)
        self.assertEqual(len(tools), 1)
        # Candidates are retrievable as records and nothing more: the registry
        # carries no wiring or promotion state for them.
        self.assertNotIn("wired", self.service.packs()["packs"]["pack-1"]["versions"]["1"])


if __name__ == "__main__":
    unittest.main()
