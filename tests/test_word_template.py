"""S6 content-control-only external DOCX contract tests."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/workflow-tools"))

from harness.word_template import (  # noqa: E402
    WordTemplateError, apply_external_template, load_template_map, protected_fingerprint,
    template_root_from_env,
)

HEADER = '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>固定页眉</w:t></w:r></w:p></w:hdr>'
STYLES = '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:styleId="Normal"/><w:style w:type="paragraph" w:styleId="ListParagraph"/><w:style w:type="table" w:styleId="TableGrid"/></w:styles>'
NUMBERING = '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'


def _control(name: str, placeholder: str) -> str:
    return f'<w:sdt><w:sdtPr><w:alias w:val="{name}"/><w:tag w:val="{name}"/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>{placeholder}</w:t></w:r></w:p></w:sdtContent></w:sdt>'


DOCUMENT = (
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    '<w:p><w:r><w:t>固定标题</w:t></w:r></w:p>'
    + _control("标题", "待填标题") + _control("正文", "待填正文")
    + _control("请求", "待填请求") + _control("证据表", "待填表格")
    + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>'
)


def _build_docx(path: Path, *, document: str = DOCUMENT, core: str = "<core/>", rels: str = "<Relationships/>") -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", STYLES)
        archive.writestr("word/numbering.xml", NUMBERING)
        archive.writestr("word/header1.xml", HEADER)
        archive.writestr("word/_rels/document.xml.rels", rels)
        archive.writestr("docProps/core.xml", core)
    return path


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WordTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "templates"
        self.root.mkdir()
        self.template = _build_docx(self.root / "complaint.docx")
        self._write_map(_hash(self.template))
        self.target = Path(self.temp.name) / "out" / "final.docx"
        self.fills = {
            "标题": {"kind": "text", "text": "民事起诉状"},
            "正文": {"kind": "paragraphs", "items": ["事实一", "事实二"], "style_id": "Normal"},
            "请求": {"kind": "list", "items": ["请求一", "请求二"], "style_id": "ListParagraph", "num_id": "1", "level": 0},
            "证据表": {"kind": "table", "rows": [["名称", "证明目的"], ["合同", "法律关系"]], "style_id": "TableGrid"},
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write_map(self, digest: str, template_file: str = "complaint.docx") -> None:
        (self.root / "template-map.yaml").write_text(
            f'''schema_version: "1.0"
document_types:
  complaint:
    template_id: complaint-v1
    template_file: {template_file}
    template_sha256: "{digest}"
    slots:
      - slot_name: 标题
        content_kind: text
      - slot_name: 正文
        content_kind: paragraphs
      - slot_name: 请求
        content_kind: list
      - slot_name: 证据表
        content_kind: table
''', encoding="utf-8")

    def test_controlled_text_paragraph_list_table_and_protected_structure(self) -> None:
        before = _hash(self.template)
        protected = protected_fingerprint(self.template, set(self.fills))
        result = apply_external_template(self.root, "complaint", self.target, self.fills)
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(_hash(self.template), before)
        self.assertEqual(protected_fingerprint(self.target, set(self.fills)), protected)
        with zipfile.ZipFile(self.target) as output, zipfile.ZipFile(self.template) as source:
            xml = output.read("word/document.xml").decode()
            self.assertIn("民事起诉状", xml)
            self.assertIn('<w:numId w:val="1"/>', xml)
            self.assertIn('<w:tblStyle w:val="TableGrid"/>', xml)
            self.assertEqual(output.read("word/header1.xml"), source.read("word/header1.xml"))
            self.assertIn("<w:sectPr>", xml)

    def test_template_hash_drift_and_source_path_escape_fail_closed(self) -> None:
        self._write_map("0" * 64)
        with self.assertRaisesRegex(WordTemplateError, "template_hash_drift"):
            apply_external_template(self.root, "complaint", self.target, self.fills)
        self._write_map(_hash(self.template), "../escape.docx")
        with self.assertRaisesRegex(WordTemplateError, "template_path_escape"):
            load_template_map(self.root)

    def test_only_unique_content_controls_are_accepted(self) -> None:
        duplicate = DOCUMENT + _control("标题", "duplicate")
        _build_docx(self.template, document=duplicate)
        self._write_map(_hash(self.template))
        with self.assertRaisesRegex(WordTemplateError, "template_content_control_invalid"):
            apply_external_template(self.root, "complaint", self.target, self.fills)

    def test_missing_style_numbering_and_bad_table_shape_fail_closed(self) -> None:
        bad = dict(self.fills)
        bad["正文"] = {"kind": "paragraphs", "items": ["x"], "style_id": "Missing"}
        with self.assertRaisesRegex(WordTemplateError, "template_style_missing"):
            apply_external_template(self.root, "complaint", self.target, bad)
        bad = dict(self.fills)
        bad["请求"] = {"kind": "list", "items": ["x"], "style_id": "ListParagraph", "num_id": "9", "level": 0}
        with self.assertRaisesRegex(WordTemplateError, "template_numbering_missing"):
            apply_external_template(self.root, "complaint", self.target, bad)
        bad = dict(self.fills)
        bad["证据表"] = {"kind": "table", "rows": [["a"], ["b", "c"]], "style_id": "TableGrid"}
        with self.assertRaisesRegex(WordTemplateError, "table_shape"):
            apply_external_template(self.root, "complaint", self.target, bad)

    def test_privacy_external_relationship_placeholder_and_existing_output(self) -> None:
        _build_docx(self.template, core="<core>SECRET-LEAK</core>")
        self._write_map(_hash(self.template))
        with self.assertRaisesRegex(WordTemplateError, "privacy_violation"):
            apply_external_template(self.root, "complaint", self.target, self.fills, forbidden_values=["SECRET-LEAK"])
        _build_docx(self.template, rels='<Relationships><Relationship TargetMode="External"/></Relationships>')
        self._write_map(_hash(self.template))
        with self.assertRaisesRegex(WordTemplateError, "external_relationship_forbidden"):
            apply_external_template(self.root, "complaint", self.target, self.fills)
        _build_docx(self.template)
        self._write_map(_hash(self.template))
        self.target.parent.mkdir(exist_ok=True)
        self.target.write_bytes(b"existing")
        with self.assertRaisesRegex(WordTemplateError, "output_exists_refused"):
            apply_external_template(self.root, "complaint", self.target, self.fills)

    def test_semantic_xml_blocks_external_relationship_variants(self) -> None:
        variants = (
            "<Relationships><Relationship TargetMode='External' Target='https://example.invalid/a'/></Relationships>",
            "<p:Relationships xmlns:p='urn:rels'><p:Relationship p:Target='https://example.invalid/b' p:TargetMode='External'/></p:Relationships>",
            "<Relationships><Relationship Target='https://example.invalid/c' Id='rId1' TargetMode='External'/></Relationships>",
        )
        for index, rels in enumerate(variants):
            with self.subTest(index=index):
                _build_docx(self.template, rels=rels)
                self._write_map(_hash(self.template))
                with self.assertRaisesRegex(WordTemplateError, "external_relationship_forbidden"):
                    apply_external_template(self.root, "complaint", self.target, self.fills)
                self.assertFalse(self.target.exists())

    def test_semantic_xml_blocks_split_normalized_privacy_and_placeholders(self) -> None:
        cases = (
            ("<core><a>SECRET-</a><b>LEAK</b></core>", ["SECRET-LEAK"], "privacy_violation"),
            ("<core><a>Cafe\u0301</a></core>", ["Café"], "privacy_violation"),
            ("<core><a>{{CUS</a><b>TOMER}}</b></core>", [], "template_placeholder_unclosed"),
            ("<core><a>【待</a><b>填写】</b></core>", [], "template_placeholder_unclosed"),
        )
        for index, (core, forbidden, error) in enumerate(cases):
            with self.subTest(index=index):
                _build_docx(self.template, core=core)
                self._write_map(_hash(self.template))
                with self.assertRaisesRegex(WordTemplateError, error):
                    apply_external_template(
                        self.root, "complaint", self.target, self.fills, forbidden_values=forbidden,
                    )
                self.assertFalse(self.target.exists())

    def test_malformed_xml_closes_while_internal_relationship_remains_valid(self) -> None:
        _build_docx(self.template, core="<core><broken></core>")
        self._write_map(_hash(self.template))
        with self.assertRaisesRegex(WordTemplateError, "template_ooxml_invalid"):
            apply_external_template(self.root, "complaint", self.target, self.fills)
        self.assertFalse(self.target.exists())

        _build_docx(
            self.template,
            core="<core><a>合法</a><b>拆分正文</b></core>",
            rels="<Relationships><Relationship TargetMode='Internal' Target='styles.xml'/></Relationships>",
        )
        self._write_map(_hash(self.template))
        result = apply_external_template(self.root, "complaint", self.target, self.fills)
        self.assertEqual(result["status"], "APPLIED")

    def test_root_absence_unknown_type_and_temp_cleanup(self) -> None:
        os.environ.pop("LH_WORD_TEMPLATE_ROOT", None)
        self.assertIsNone(template_root_from_env())
        with self.assertRaisesRegex(WordTemplateError, "template_missing"):
            apply_external_template(self.root, "unknown", self.target, self.fills)
        self.assertEqual(list(Path(self.temp.name).rglob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
