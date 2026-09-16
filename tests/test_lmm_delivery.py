"""H-01/H-02/H-03 regressions for ``lmm_document`` against the REAL DOCX.

Every assertion reads the actual delivered file back (body paragraphs and
table cells via python-docx, plus a raw OOXML part scan) — never just the
receipt. These cases mirror ``regressions/math-downstream-cases.json``
H-01 (zip truncation), H-02 (projection disconnect) and H-03 (plaintext
mislabelled as a hash).
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docx import Document  # noqa: E402

from legal_harness.integrations.lmm.lmm_contracts import CondRuling  # noqa: E402
from legal_harness.integrations.lmm.lmm_document import (  # noqa: E402
    DeliveryContent,
    DocumentDeliveryError,
    check_document_delivery,
    render_delivery_docx,
)


def readback_texts(path: Path) -> list[str]:
    """Body paragraphs plus table cells of the ACTUAL delivered file, in order."""
    document = Document(str(path))
    texts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            texts.extend(cell.text for cell in row.cells)
    return texts


def readback_raw_parts(path: Path) -> str:
    """Concatenated text of every XML part in the delivered OOXML package."""
    parts: list[str] = []
    with zipfile.ZipFile(path, "r") as archive:
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                parts.append(archive.read(name).decode("utf-8", errors="replace"))
    return "\n".join(parts)


class DeliveryRenderBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def render(
        self,
        segments: tuple[str, ...],
        rulings=(),
        *,
        keyed=(("matter", "ROOT07"),),
        segment_assumptions=None,
        **kwargs,
    ):
        target = Path(self.tmp.name) / f"delivery-{self.id().rsplit('.', 1)[-1]}.docx"
        content = DeliveryContent(keyed_fields=keyed, segments=segments)
        receipt = render_delivery_docx(
            target,
            "legal_opinion",
            "H-01/H-02/H-03 回归文书",
            content,
            list(rulings),
            segment_assumptions=segment_assumptions,
            **kwargs,
        )
        return target, receipt


class TestH01NoSilentTruncation(DeliveryRenderBase):
    """H-01: ``zip(rulings, segments)`` silently dropped the second segment of
    the current lmm_e2e shape (1 ruling, 2 segments)."""

    def test_undeclared_shape_mismatch_is_a_typed_rejection(self) -> None:
        # One ruling, two segments, NO declared pairing: pre-fix this rendered
        # "successfully" while dropping segment 2 — the exact H-01 defect.
        with self.assertRaises(DocumentDeliveryError) as ctx:
            self.render(
                ("conditional conclusion payload", "自由表述第二段"),
                [CondRuling.conditional(7, "policy_p")],
            )
        self.assertIn("delivery_shape_mismatch", str(ctx.exception))

    def test_declared_one_to_many_delivers_every_segment_in_order(self) -> None:
        segments = (
            "assumption 7 holds: repayment schedule stands",
            "普通无条件工作段：中文正文、引号\"保留\"与反斜杠\\保留",
            "",
        )
        target, receipt = self.render(
            segments,
            [CondRuling.conditional(7, "policy_p")],
            segment_assumptions=(7, None, None),
        )
        texts = readback_texts(target)
        joined = "\n".join(texts)
        # Ruled segment carries its assumption binding...
        self.assertIn("assumption#7:policy_p:assumption 7 holds", joined)
        # ...and BOTH ordinary work segments survive verbatim, in order.
        self.assertIn("普通无条件工作段：中文正文、引号\"保留\"与反斜杠\\保留", joined)
        self.assertLess(
            joined.index("assumption 7 holds"),
            joined.index("普通无条件工作段"),
        )
        self.assertIn("matter", joined)
        self.assertIn("ROOT07", joined)
        # Empty segment was checked and delivered (empty paragraph allowed).
        self.assertEqual(
            [segment["status"] for segment in receipt["document_delivery_check"]["segment_checks"]][0],
            "FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY",
        )

    def test_reverse_shape_two_rulings_one_segment_rejected(self) -> None:
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_shape_mismatch"):
            self.render(
                ("only segment",),
                [CondRuling.conditional(1, "p1"), CondRuling.conditional(2, "p2")],
            )

    def test_zero_rulings_ordinary_work_segments_delivered(self) -> None:
        target, _ = self.render(
            ("工作段一", "工作段二"),
            [],
            segment_assumptions=(None, None),
        )
        joined = "\n".join(readback_texts(target))
        self.assertIn("工作段一", joined)
        self.assertIn("工作段二", joined)

    def test_empty_delivery_is_valid(self) -> None:
        target, receipt = self.render((), [])
        self.assertTrue(target.is_file())
        self.assertEqual(receipt["document_delivery_check"]["segment_checks"], [])

    def test_unknown_and_unused_assumptions_rejected(self) -> None:
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_segment_assumption_unknown"):
            self.render(("s",), [], segment_assumptions=(3,))
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_ruling_not_rendered"):
            self.render(
                ("s",),
                [CondRuling.conditional(1, "p1"), CondRuling.conditional(2, "p2")],
                segment_assumptions=(1,),
            )

    def test_duplicate_assumption_ids_in_rulings_rejected(self) -> None:
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_ruling_duplicate_assumption"):
            self.render(
                ("s1", "s2"),
                [CondRuling.conditional(1, "p"), CondRuling.conditional(1, "p")],
                segment_assumptions=(1, 1),
            )

    def test_mapping_length_must_match_segments(self) -> None:
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_shape_mismatch"):
            self.render(("s1", "s2"), [], segment_assumptions=(None,))


class TestH02ProtectedProjection(DeliveryRenderBase):
    """H-02: the observer PASS must not authorize exporting the protected
    field's value; the real export follows the allowed field projection."""

    def test_protected_value_absent_from_real_export(self) -> None:
        secret = "SECRET-H02-WORKING-NOTES"
        target, receipt = self.render(
            ("工作段",),
            [],
            segment_assumptions=(None,),
            keyed=(
                ("public_summary", "可公开摘要"),
                ("internal_working_notes", secret),
            ),
            protected_keys=("internal_working_notes",),
        )
        # The observer check passes...
        self.assertTrue(
            receipt["document_delivery_check"]["law_checks"][-1]["holds"]
        )
        # ...and the ACTUAL file (body, tables, headers/footers, custom
        # properties — every XML part) does not carry the protected value.
        self.assertNotIn(secret, readback_raw_parts(target))
        self.assertNotIn("internal_working_notes", readback_raw_parts(target))
        # Allowed field survives.
        self.assertIn("可公开摘要", "\n".join(readback_texts(target)))

    def test_same_value_in_ordinary_field_is_not_removed(self) -> None:
        shared = "SHARED-BETWEEN-FIELDS"
        target, _ = self.render(
            ("工作段",),
            [],
            segment_assumptions=(None,),
            keyed=(
                ("public_note", shared),
                ("internal_working_notes", shared),
            ),
            protected_keys=("internal_working_notes",),
        )
        # Field-identity rule: the ordinary field keeps the shared value.
        self.assertIn(shared, "\n".join(readback_texts(target)))

    def test_reserved_fill_key_conflict_is_explicit(self) -> None:
        with self.assertRaisesRegex(DocumentDeliveryError, "delivery_reserved_key_conflict"):
            self.render(
                ("s",),
                [CondRuling.conditional(7, "p")],
                segment_assumptions=(7,),
                keyed=(("conditional_conclusions", "用户键"),),
            )

    def test_export_receipt_records_projection(self) -> None:
        _, receipt = self.render(
            ("s",),
            [],
            segment_assumptions=(None,),
            keyed=(
                ("a", "1"),
                ("internal_working_notes", "NOTES-H02-PROJECTION"),
                ("b", "2"),
            ),
            protected_keys=("internal_working_notes",),
        )
        self.assertEqual(receipt["exported_field_keys"], ["a", "b"])
        self.assertEqual(receipt["protected_keys_excluded"], ["internal_working_notes"])


class TestH03DigestNotPlaintext(DeliveryRenderBase):
    """H-03: ``segment[:24]`` mislabelled as a hash; rendered preview leaked
    segment text into the audit record; debug statuses polluted the body."""

    def test_segment_check_carries_true_sha256_and_no_preview(self) -> None:
        segment = "敏感合成正文片段-H03"
        check = check_document_delivery(
            DeliveryContent(keyed_fields=(("k", "v"),), segments=(segment,))
        )
        record = check["segment_checks"][0]
        self.assertEqual(
            record["segment_sha256"],
            hashlib.sha256(segment.encode("utf-8")).hexdigest(),
        )
        self.assertNotIn("segment_sha256_prefix", record)
        self.assertNotIn("rendered", record)
        # The audit record must not carry the plaintext segment.
        self.assertNotIn(segment, repr(record))
        self.assertEqual(check["schema_version"], "lmm-document-delivery/2")

    def test_canary_never_appears_in_audit_record(self) -> None:
        canary = "CANARY-SENSITIVE-SEGMENT-999"
        check = check_document_delivery(
            DeliveryContent(keyed_fields=(), segments=(canary,))
        )
        self.assertNotIn(canary, repr(check))

    def test_legacy_receipt_witness_identified_read_only(self) -> None:
        from legal_harness.integrations.lmm.lmm_document import read_segment_witness

        legacy = {
            "schema_version": "lmm-document-delivery/1",
            "segment_sha256_prefix": "旧收据正文切片24字",
            "plain": True,
            "status": "FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY",
        }
        reading = read_segment_witness(legacy)
        self.assertEqual(reading["semantics"], "legacy_plaintext_slice_not_a_digest")
        # Read-only: the historical value is not rewritten or upgraded.
        self.assertEqual(legacy["segment_sha256_prefix"], "旧收据正文切片24字")
        self.assertNotIn("segment_sha256", legacy)

        modern = {
            "schema_version": "lmm-document-delivery/2",
            "segment_sha256": "a" * 64,
        }
        self.assertEqual(read_segment_witness(modern)["semantics"], "sha256_digest")

    def test_unformalized_status_stays_out_of_document_body(self) -> None:
        target, receipt = self.render(
            ('自由表述含引号"归还"：超出受支持语法',),
            [],
            segment_assumptions=(None,),
        )
        raw = readback_raw_parts(target)
        self.assertNotIn("UNFORMALIZED_DELIVERY", raw)
        self.assertNotIn("未形式化交付", raw)
        # The engineering status lives in the receipt metadata instead.
        self.assertEqual(
            receipt["document_delivery_check"]["formalization_status"],
            "UNFORMALIZED_DELIVERY",
        )
        # ...and the out-of-grammar content itself is delivered untouched.
        self.assertIn('自由表述含引号"归还"', "\n".join(readback_texts(target)))


if __name__ == "__main__":
    unittest.main()
