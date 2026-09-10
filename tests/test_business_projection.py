"""Route-1 H08/H15: business result projection guarantees (BC13–BC16, BC20)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.business.projection import (  # noqa: E402
    BusinessProjectionError,
    project_business_result,
    project_business_results,
)


def result_row(**changes) -> dict:
    row = {
        "task_id": "principal", "issue_id": "issue-principal",
        "requirement_id": "req-1", "profile": "conditional_principal/1",
        "completion": "EXACT",
        "balances": {"R": "880", "C": "880", "U": "0"},
        "analytics": {
            "expected": {"C": "880", "U": "0", "R": "880"},
            "threshold_probability": {"t": "800", "p": "3/5"},
            "settlement_interval": {"lo": "790", "hi": "930"},
        },
        "worlds": [
            {"world_key": "recognized_true", "C": "700", "U": "0", "status": "found"},
            {"world_key": "recognized_false", "C": "1000", "U": "0", "status": "found"},
        ],
        "empirical_status": "synthetic",
        "open_obligations": ["条件：以在案证据认定为准"],
        "checker_version": "checker/1",
    }
    row.update(changes)
    return row


class GuaranteeLabelTests(unittest.TestCase):
    def test_main_fixture_numbers_render(self) -> None:
        # BC13 frozen main example values pass through verbatim.
        projected = project_business_result(result_row())
        text = projected["display_markdown"]
        self.assertIn("E[C]=880", text)
        self.assertIn("P(C≥800)=3/5", text)
        self.assertIn("[790, 930]", text)

    def test_overpayment_semantics_keep_names_separate(self) -> None:
        # BC14: U>0 with negative R must read as overpayment, not a claim.
        row = result_row(
            balances={"R": "-20", "C": "0", "U": "80"},
            analytics={"expected": {"C": "60", "U": "80", "R": "-20"}},
        )
        text = project_business_result(row)["display_markdown"]
        self.assertIn("超付金额U（非负）：80", text)
        self.assertIn("-20", text)
        self.assertNotIn("可主张金额C（非负）：80", text)

    def test_partial_completion_never_claims_full_range(self) -> None:
        # BC15: one found world stays partial; interval is not a full range.
        row = result_row(completion="INNER", worlds=[
            {"world_key": "recognized_true", "C": "700", "U": "0", "status": "found"},
            {"world_key": "recognized_false", "C": "1000", "U": "0", "status": "pending"},
        ])
        projected = project_business_result(row)
        text = projected["display_markdown"]
        self.assertIn("仅内含已证子集", text)
        self.assertIn("未决世界", text)
        self.assertIn("不是全部", text)
        self.assertIn("未声称这是合法全范围", text)
        self.assertFalse(projected["guarantee_labels"]["full_range_claimed"])
        self.assertFalse(projected["guarantee_labels"]["exact_enumeration"])

    def test_pending_completion_reported_as_undecided(self) -> None:
        row = result_row(completion="PENDING", worlds=[])
        projected = project_business_result(row)
        self.assertIn("未决", projected["display_markdown"])
        self.assertFalse(projected["guarantee_labels"]["court_finding_claimed"])

    def test_synthetic_probability_is_labelled_not_win_rate(self) -> None:
        # BC20: synthetic model numbers never read as a calibrated forecast.
        projected = project_business_result(result_row())
        text = projected["display_markdown"]
        self.assertIn("未经真实数据校准", text)
        self.assertIn("不等于法院认定", text)
        self.assertFalse(projected["guarantee_labels"]["calibrated_win_rate_claimed"])

    def test_open_obligations_survive_rendering(self) -> None:
        projected = project_business_result(result_row())
        self.assertIn("以在案证据认定为准", projected["display_markdown"])

    def test_unknown_completion_kind_refused(self) -> None:
        with self.assertRaises(BusinessProjectionError):
            project_business_result(result_row(completion="MOSTLY_DONE"))

    def test_missing_task_identity_refused(self) -> None:
        row = result_row()
        del row["task_id"]
        with self.assertRaises(BusinessProjectionError):
            project_business_result(row)


class RunLevelTests(unittest.TestCase):
    def test_pending_rows_are_not_absorbed_by_completed_ones(self) -> None:
        run = {"business_results": [
            result_row(),
            result_row(task_id="overpayment", completion="PENDING", worlds=[]),
        ]}
        projected = project_business_results(run)
        self.assertEqual(projected["completed_count"], 1)
        self.assertEqual(projected["pending_count"], 1)
        self.assertIn("1项仍未决", projected["display_markdown"])
        self.assertIn("不会被已决项吸收", projected["display_markdown"])

    def test_empty_business_results_refused(self) -> None:
        with self.assertRaises(BusinessProjectionError):
            project_business_results({"business_results": []})


if __name__ == "__main__":
    unittest.main()
