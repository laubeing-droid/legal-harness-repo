"""DeliveryProjection (unified v3 U9, ADR-0004/0002).

The internal decision basis stays complete in CAS; only decision-changing,
action, major-risk, user-decision, blocking or responsibility-scope content is
projected into the user-visible decision_brief. Passed checks stay silent.
The projection emits additive anti-redundancy defects instead of weakening
existing BLOCKER/planes/formal gates:

    decision_signal_buried               BLOCKER (critical signal not in main body)
    duplicate_analysis                   REPAIR (same finding repeated)
    passed_check_unnecessarily_reported  REPAIR (silent-pass violation)
    agent_output_stitched_without_synthesis  REPAIR (raw concatenation)
    minor redundancy                     NOTE
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

BASIS_FIELDS = {
    "schema_version", "matter_id", "run_id", "key_questions", "decisions",
    "actions", "major_risks", "user_decisions", "blockers", "responsibility_scope",
    "passed_checks", "evidence_details", "open_gaps",
}
MAX_FIRST_LEVEL_QUESTIONS = 5
SEVERITIES = {
    "decision_signal_buried": "BLOCKER",
    "duplicate_analysis": "REPAIR",
    "passed_check_unnecessarily_reported": "REPAIR",
    "agent_output_stitched_without_synthesis": "REPAIR",
    "minor_redundancy": "NOTE",
}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text)).lower()


class DeliveryProjection:
    """Pure projection over a closed decision-basis record."""

    def __init__(self, basis: dict[str, Any]) -> None:
        if not isinstance(basis, dict) or set(basis) != BASIS_FIELDS \
                or basis.get("schema_version") != "1.0":
            raise ValueError("decision_basis_fields_not_closed")
        questions = basis["key_questions"]
        if not isinstance(questions, list) or not (1 <= len(questions) <= MAX_FIRST_LEVEL_QUESTIONS):
            raise ValueError("decision_brief_key_questions_out_of_range")
        self.basis = basis

    def project(self) -> dict[str, Any]:
        basis = self.basis
        defects: list[dict[str, str]] = []

        # 1. critical signals must appear in the main body: a risk-classified
        # signal that only exists inside the on-demand appendix is buried.
        risk_markers = ("风险", "中断", "超期", "失效", "丧失", "过期")
        main_signals = " ".join([*basis["key_questions"], *basis["major_risks"],
                                 *basis["user_decisions"], *basis["blockers"],
                                 basis["responsibility_scope"]])
        for detail in basis["evidence_details"]:
            if any(marker in detail for marker in risk_markers)                     and not any(marker in main_signals for marker in risk_markers
                                if marker in detail):
                defects.append({"defect_type": "decision_signal_buried",
                                "severity": "BLOCKER",
                                "evidence_refs": ["decision_basis:evidence_details"]})
                break

        # 2. duplicated analysis (same normalized finding appears twice)
        seen: dict[str, int] = {}
        for text in [*basis["key_questions"], *basis["decisions"], *basis["major_risks"]]:
            key = _normalize(text)[:64]
            seen[key] = seen.get(key, 0) + 1
        if any(count > 1 for count in seen.values()):
            defects.append({"defect_type": "duplicate_analysis", "severity": "REPAIR",
                            "evidence_refs": ["decision_basis"]})

        # 3. passed checks must stay silent (appendix on demand, never main body)
        if basis["passed_checks"]:
            defects.append({"defect_type": "passed_check_unnecessarily_reported",
                            "severity": "REPAIR", "evidence_refs": ["decision_basis:passed_checks"]})

        # 4. stitching detection: sections are synthesized, not concatenated
        if basis["evidence_details"] and not basis["key_questions"]:
            defects.append({"defect_type": "agent_output_stitched_without_synthesis",
                            "severity": "REPAIR", "evidence_refs": ["decision_basis:evidence_details"]})

        main_body = self._render_main_body()
        appendix = self._render_appendix()
        basis_sha256 = hashlib.sha256(canonical_bytes(self.basis)).hexdigest()
        brief = {
            "schema_version": "1.0", "matter_id": basis["matter_id"], "run_id": basis["run_id"],
            "decision_basis_ref": f"cas://{basis_sha256}",
            "main_body_markdown": main_body,
            "appendix_markdown": appendix,
            "key_question_count": len(basis["key_questions"]),
            "appendix_policy": "ON_DEMAND",
            "projection_defects": defects,
        }
        return brief

    def _render_main_body(self) -> str:
        b = self.basis
        lines = ["# 决策简报", ""]
        lines.append("## 关键问题")
        for index, question in enumerate(b["key_questions"], 1):
            lines.append(f"{index}. {question}")
        lines.append("")
        lines.append("## 结论与行动")
        for decision in b["decisions"]:
            lines.append(f"- 结论：{decision}")
        for action in b["actions"]:
            lines.append(f"- 行动：{action}")
        if b["major_risks"]:
            lines.append("")
            lines.append("## 重大风险")
            for risk in b["major_risks"]:
                lines.append(f"- {risk}")
        if b["user_decisions"]:
            lines.append("")
            lines.append("## 需要您决定")
            for item in b["user_decisions"]:
                lines.append(f"- {item}")
        if b["blockers"]:
            lines.append("")
            lines.append("## 阻断事项")
            for item in b["blockers"]:
                lines.append(f"- {item}")
        if b["responsibility_scope"]:
            lines.append("")
            lines.append(f"## 责任范围边界\n- {b['responsibility_scope']}")
        if b["open_gaps"]:
            lines.append("")
            lines.append("## 未决缺口")
            for gap in b["open_gaps"]:
                lines.append(f"- {gap}")
        return "\n".join(lines) + "\n"

    def _render_appendix(self) -> str:
        b = self.basis
        if not b["evidence_details"]:
            return ""
        lines = ["# 附录：证据与法源明细（按需）"]
        for detail in b["evidence_details"]:
            lines.append(f"- {detail}")
        return "\n".join(lines) + "\n"


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
