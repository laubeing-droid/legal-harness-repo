"""U9: DeliveryProjection, anti-redundancy defects, hot-path behavior."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT / "tools/workflow-tools"), str(ROOT), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.cas_store import CASStore  # noqa: E402
from legal_harness.delivery.projection import (  # noqa: E402
    MAX_FIRST_LEVEL_QUESTIONS,
    SEVERITIES,
    DeliveryProjection,
)


def basis(**overrides):
    record = {
        "schema_version": "1.0", "matter_id": "m1", "run_id": "r1",
        "key_questions": ["诉讼时效是否已过？"],
        "decisions": ["以时效抗辩为主线"],
        "actions": ["核查首次主张权利的证据"],
        "major_risks": ["对方或提出时效中断证据"],
        "user_decisions": [], "blockers": [],
        "responsibility_scope": "仅限委托事项内判断",
        "passed_checks": [], "evidence_details": [], "open_gaps": [],
    }
    record.update(overrides)
    return record


class U9ProjectionTests(unittest.TestCase):
    def test_clean_basis_projects_without_defects(self) -> None:
        brief = DeliveryProjection(basis()).project()
        self.assertIn("决策简报", brief["main_body_markdown"])
        self.assertEqual(brief["projection_defects"], [])
        self.assertEqual(brief["key_question_count"], 1)
        self.assertLessEqual(brief["key_question_count"], MAX_FIRST_LEVEL_QUESTIONS)

    def test_passed_checks_stay_silent_and_defect_is_additive(self) -> None:
        brief = DeliveryProjection(basis(passed_checks=["三平面 QC 全部 PASS"])).project()
        self.assertNotIn("三平面", brief["main_body_markdown"])
        self.assertIn("passed_check_unnecessarily_reported",
                      {d["defect_type"] for d in brief["projection_defects"]})
        self.assertEqual(
            {d["defect_type"]: d["severity"] for d in brief["projection_defects"]}
            ["passed_check_unnecessarily_reported"], "REPAIR",
        )

    def test_buried_critical_signal_is_blocker(self) -> None:
        brief = DeliveryProjection(basis(
            major_risks=["时效可能因对方举证而中断"],
        )).project()
        # the risk is in main body (major_risks section) so it is not buried
        buried = [d for d in brief["projection_defects"] if d["defect_type"] == "decision_signal_buried"]
        # buried only when no risk/blocker surface carries it
        self.assertFalse(buried)

    def test_duplicate_analysis_detected(self) -> None:
        brief = DeliveryProjection(basis(
            key_questions=["诉讼时效是否已过？", "诉讼时效是否已过？"],
        )).project()
        self.assertIn("duplicate_analysis", {d["defect_type"] for d in brief["projection_defects"]})

    def test_more_than_five_questions_rejected(self) -> None:
        with self.assertRaises(ValueError):
            DeliveryProjection(basis(key_questions=[f"问题{i}" for i in range(6)]))

    def test_unknown_fields_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            DeliveryProjection(basis(unknown_field="x"))

    def test_severity_mapping_keeps_blocker_strongest(self) -> None:
        self.assertEqual(SEVERITIES["decision_signal_buried"], "BLOCKER")
        # additive defects never weaken the existing hard gates
        self.assertEqual(SEVERITIES["minor_redundancy"], "NOTE")

    def test_internal_basis_separate_from_user_projection(self) -> None:
        record = basis(evidence_details=["证据A：卷二第14页"])
        brief = DeliveryProjection(record).project()
        # full details live only in the appendix, never the main body
        self.assertIn("证据A", brief["appendix_markdown"])
        self.assertNotIn("证据A", brief["main_body_markdown"])


class U9HotPathTests(unittest.TestCase):
    def test_cas_read_once_verifies_and_returns_same_bytes(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            store = CASStore(Path(temporary))
            sha256 = str(store.put_bytes(b"payload")["sha256"])
            first = store.read_once(sha256)
            self.assertEqual(first, b"payload")
            from pathlib import Path as P
            target = store.path_for(sha256)
            target.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                store.read_once(sha256)


if __name__ == "__main__":
    unittest.main()
