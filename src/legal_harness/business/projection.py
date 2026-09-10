"""User-facing projection of JC ``business_results`` (route-1 H08/H15).

The user reads: the question, the result, the facts/rules it depends on, the
conditions that must survive, the undecided branches and the next step. The
machine state (schema, identity, witness refs) stays internal — no JSON dump
is pasted into the display, and no guarantee is strengthened in wording.

Hard constraints enforced by construction (route-1 plan §6):
- R (raw signed remainder), C (non-negative claim) and U (overpayment) keep
  their names; a conditional probability is never worded as a court finding
  or a calibrated win rate;
- one found scenario is never "全部"; a found endpoint is never the "合法全范围";
- assumptions, branches and opposing views survive rendering;
- an unfinished component never erases a finished one, and a partially
  complete requirement is never reported as fully complete;
- predicted candidates and the normatively allowed set are displayed as
  separate guarantees.
"""

from __future__ import annotations

from typing import Any

COMPLETION_KINDS = frozenset({"EXACT", "INNER", "OUTER", "PENDING"})
RESULT_FIELDS_REQUIRED = frozenset({
    "task_id", "completion",
})
BALANCE_LABELS = {
    "R": "余额R（原始带符号，主张为正、超付为负）",
    "C": "可主张金额C（非负）",
    "U": "超付金额U（非负）",
}
EMPIRICAL_LABELS = {
    "synthetic": "合成演算：概率来自设定模型，未经真实数据校准",
    "uncalibrated": "模型未经真实样本校准：数字是条件推演，不是胜率承诺",
    "calibrated": "经校准模型（证据范围见运行记录）",
}


class BusinessProjectionError(ValueError):
    pass


def _require(result: dict[str, Any], field: str) -> Any:
    if field not in result:
        raise BusinessProjectionError(f"business_result_field_missing:{field}")
    return result[field]


def project_business_result(result: dict[str, Any]) -> dict[str, Any]:
    """Render one business result row for the user; machine state kept whole."""
    if not isinstance(result, dict):
        raise BusinessProjectionError("business_result_not_object")
    for field in RESULT_FIELDS_REQUIRED:
        _require(result, field)
    completion = str(_require(result, "completion"))
    if completion not in COMPLETION_KINDS:
        raise BusinessProjectionError(f"business_completion_kind_invalid:{completion}")

    lines: list[str] = [f"## 业务任务：{result['task_id']}"]
    issue = result.get("issue_id")
    if issue:
        lines.append(f"- 对应争点：{issue}")
    requirement = result.get("requirement_id")
    if requirement:
        lines.append(f"- 对应需求：{requirement}")
    lines.append(f"- 完成程度：{completion_display(completion)}")

    balances = result.get("balances")
    if isinstance(balances, dict):
        lines.append("- 金额口径：")
        for key in ("R", "C", "U"):
            if key in balances:
                lines.append(f"  - {BALANCE_LABELS[key]}：{balances[key]}")
    analytics = result.get("analytics")
    if isinstance(analytics, dict):
        expected = analytics.get("expected")
        if isinstance(expected, dict):
            lines.append(
                f"- 期望值（同一世界分布）：E[C]={expected.get('C')}, "
                f"E[U]={expected.get('U')}, E[R]={expected.get('R')}"
            )
        threshold = analytics.get("threshold_probability")
        if isinstance(threshold, dict):
            lines.append(
                f"- 条件概率P(C≥{threshold.get('t')})={threshold.get('p')}（基于本任务设定的模型权重）"
            )
        interval = analytics.get("settlement_interval")
        if isinstance(interval, dict):
            lo, hi = interval.get("lo"), interval.get("hi")
            if completion == "EXACT":
                lines.append(f"- 和解候选区间[{lo}, {hi}]与允许集合的交集已完整计算")
            else:
                lines.append(f"- 当前仅得区间端点[{lo}, {hi}]，未声称这是合法全范围")

    worlds = result.get("worlds")
    if isinstance(worlds, list) and worlds:
        found = [world for world in worlds if world.get("status") == "found"]
        pending = [world for world in worlds if world.get("status") == "pending"]
        if found:
            shown = "、".join(str(world.get("world_key")) for world in found)
            suffix = "" if completion == "EXACT" else "（仅为已找到的世界，不是全部）"
            lines.append(f"- 已求解世界：{shown}{suffix}")
        if pending:
            shown = "、".join(str(world.get("world_key")) for world in pending)
            lines.append(f"- 未决世界（未求解，不是被排除）：{shown}")

    empirical = result.get("empirical_status")
    threshold_probability = isinstance(analytics, dict) and isinstance(
        analytics.get("threshold_probability"), dict,
    )
    if empirical or threshold_probability:
        empirical = str(empirical or "uncalibrated")
        lines.append(f"- 概率口径：{EMPIRICAL_LABELS.get(empirical, EMPIRICAL_LABELS['uncalibrated'])}")
        lines.append("- 该数字是条件模型推演，不等于法院认定，也不是真实胜率")

    legal = result.get("legal_basis_status")
    if legal:
        lines.append(f"- 法律依据状态：{legal}")
    obligations = result.get("open_obligations")
    if isinstance(obligations, list) and obligations:
        lines.append("- 待办与条件（不可在润色中消失）：")
        for obligation in obligations:
            lines.append(f"  - {obligation}")
    assumptions = result.get("assumptions")
    if isinstance(assumptions, list) and assumptions:
        lines.append("- 本结果依赖的假设：")
        for assumption in assumptions:
            lines.append(f"  - {assumption}")
    if completion in {"INNER", "OUTER", "PENDING"}:
        lines.append("- 注意：本任务未达EXACT，不存在完整枚举或全范围保证")

    return {
        "display_markdown": "\n".join(lines) + "\n",
        "internal": result,
        "completion": completion,
        "guarantee_labels": {
            "exact_enumeration": completion == "EXACT",
            "full_range_claimed": False,
            "court_finding_claimed": False,
            "calibrated_win_rate_claimed": (
                str(result.get("empirical_status") or "") == "calibrated"
            ),
        },
    }


def completion_display(completion: str) -> str:
    return {
        "EXACT": "精确完成（全部已声明世界求解并通过独立checker）",
        "INNER": "部分完成（仅内含已证子集；不冒充排除）",
        "OUTER": "外界完成（经独立证明的外部界；无外界证明时不给范围）",
        "PENDING": "未决（未找到方案不等于方案不存在）",
    }[completion]


def project_business_results(result: dict[str, Any]) -> dict[str, Any]:
    """Project a whole JC run's business_results section.

    A component that is not finished never erases a finished one; every
    result row keeps its own display and guarantee labels.
    """
    rows = result.get("business_results")
    if not isinstance(rows, list) or not rows:
        raise BusinessProjectionError("business_results_missing")
    projected = [project_business_result(row) for row in rows]
    display = "\n".join(row["display_markdown"] for row in projected)
    completed = sum(1 for row in projected if row["completion"] in {"EXACT", "INNER", "OUTER"})
    pending = len(projected) - completed
    if pending:
        display += (
            f"\n> 共{len(projected)}项业务任务：{completed}项有结果，{pending}项仍未决；"
            "未决项不会被已决项吸收。\n"
        )
    return {
        "display_markdown": display,
        "rows": projected,
        "completed_count": completed,
        "pending_count": pending,
        "internal": result,
    }
