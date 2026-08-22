"""Benchmark 漂移监控：报告序列的描述性统计与 SPC 失控告警（P3）。

统计纪律：
- 数据点 <25：仅描述性统计，显式标注 `descriptive_only=true`，禁止下控制结论；
- 数据点 ≥25：启用 SPC（3σ 控制限 + 连续 7 点同侧），失控时生成带 owner 的
  structured_open_gaps lead，并按 repair.append_failure 合同追加
  `<state_root>/benchmark/repair-timeline.json`。

数据点 = 外置状态根 `benchmark/reports/**/report-*.json`（scorer 产出），
按 generated_at 排序；纯确定性计算，无 LLM 参与，不接生产路径。
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SPC_MIN_POINTS = 25
RUN_LIMIT_SIGMA = 3.0
RUN_LIMIT_LENGTH = 7
DRIFT_OWNER = "harness-build"
ROOT = Path(__file__).resolve().parents[3]


def state_root(override: str | Path | None = None) -> Path:
    value = override or os.environ.get("LH_LEGAL_STATE_ROOT")
    if value:
        return Path(value).expanduser().resolve()
    return Path(__file__).resolve().parents[3].parent / "legal-harness-s1" / "state"


def collect_points(root: Path | None = None) -> list[dict[str, Any]]:
    """读取全部 benchmark 报告，归一为（generated_at, scenario_id, score）序列。"""

    reports_dir = state_root(root) / "benchmark" / "reports"
    points: list[dict[str, Any]] = []
    if not reports_dir.is_dir():
        return points
    for path in sorted(reports_dir.rglob("report-*.json")):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if not isinstance(report, dict):
            continue
        criteria = report.get("criteria")
        if not isinstance(criteria, list) or not criteria:
            continue
        passed = sum(1 for item in criteria if isinstance(item, dict) and item.get("result") == "PASS")
        points.append({
            "generated_at": str(report.get("generated_at", "")),
            "scenario_id": str(report.get("scenario_id", "")),
            "run_id": report.get("run_id"),
            "score": passed / len(criteria),
            "verdict": str(report.get("verdict", "")),
            "report": path.as_posix(),
        })
    points.sort(key=lambda item: item["generated_at"])
    return points


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _std(values: list[float], center: float) -> float:
    return math.sqrt(sum((value - center) ** 2 for value in values) / len(values))


def _spc_violations(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    """3σ 越限 + 连续 7 点同侧；σ=0 时同侧规则退化（等于均值不计侧）。"""

    violations: list[dict[str, Any]] = []
    upper = center + RUN_LIMIT_SIGMA * sigma
    lower = center - RUN_LIMIT_SIGMA * sigma
    for index, value in enumerate(values):
        if sigma > 0 and (value > upper or value < lower):
            violations.append({"rule": "three_sigma", "index": index, "value": value})
    side: list[int] = []
    for index, value in enumerate(values):
        if value > center:
            mark = 1
        elif value < center:
            mark = -1
        else:
            mark = 0
        if mark == 0:
            side = []
            continue
        if side and side[-1] != mark:
            side = []
        side.append(index)
        if len(side) >= RUN_LIMIT_LENGTH:
            violations.append({
                "rule": "seven_consecutive_same_side",
                "index": index,
                "side": "above_mean" if mark == 1 else "below_mean",
                "run_length": len(side),
            })
    return violations


def analyze(root: Path | None = None) -> dict[str, Any]:
    """主分析入口：<25 点描述性，≥25 点启用 SPC 并返回失控判定。"""

    points = collect_points(root)
    values = [point["score"] for point in points]
    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "data_points": len(points),
        "spc_min_points": SPC_MIN_POINTS,
    }
    if not points:
        result.update({"descriptive_only": True, "note": "no benchmark reports yet"})
        return result
    center = _mean(values)
    result.update({
        "pass_rate": sum(1 for point in points if point["verdict"] == "PASS") / len(points),
        "score_mean": center,
        "scenarios": sorted({point["scenario_id"] for point in points}),
    })
    if len(points) < SPC_MIN_POINTS:
        result.update({
            "descriptive_only": True,
            "note": f"<{SPC_MIN_POINTS} data points: descriptive statistics only, no control limits",
        })
        return result
    sigma = _std(values, center)
    violations = _spc_violations(values, center, sigma)
    result.update({
        "descriptive_only": False,
        "score_sigma": sigma,
        "control_limits": {
            "lower": center - RUN_LIMIT_SIGMA * sigma,
            "upper": center + RUN_LIMIT_SIGMA * sigma,
        },
        "violations": violations,
        "out_of_control": bool(violations),
    })
    return result


def alert_envelope(result: dict[str, Any]) -> dict[str, Any]:
    """失控告警 → repair-timeline 信封 + 带 owner 的 structured_open_gaps lead。"""

    return {
        "failure_id": "drift-monitor-out-of-control",
        "failure_class": "drift_out_of_control",
        "failed_node": "benchmark-drift-monitor",
        "failed_gate": "statistical_process_control",
        "scope": {"type": "benchmark", "id": "drift-monitor"},
        "evidence": [
            f"data_points={result['data_points']}",
            f"score_mean={result['score_mean']:.4f}",
            f"violations={json.dumps(result['violations'], ensure_ascii=False)}",
        ],
        "structured_open_gaps": [{
            "gap_id": "benchmark-drift-out-of-control",
            "owner": DRIFT_OWNER,
            "lead": (
                f"benchmark 判据通过率漂移失控（{len(result['violations'])} 项 SPC 违规），"
                f"请复核近期判据/法源/产物变更；数据点 {result['data_points']}。"
            ),
            "created_at": result["generated_at"],
        }],
        "terminal_condition": False,
        "created_at": result["generated_at"],
    }


def append_alert(root: Path | None, envelope: dict[str, Any]) -> Path:
    """按 repair.append_failure 的 JSON 数组合同追加到 benchmark/repair-timeline.json。"""

    runtime = state_root(root) / "benchmark"
    runtime.mkdir(parents=True, exist_ok=True)
    path = runtime / "repair-timeline.json"
    rows: list[dict[str, Any]] = []
    if path.is_file():
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, list):
            rows = [dict(item) for item in value if isinstance(item, dict)]
    rows.append(envelope)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)
    return path


def criterion_health(root: Path | None = None) -> dict[str, Any]:
    """判据描述性体检：逐判据通过率与区分度，显式标注“描述性”。

    纪律：数据只描述不决策——受保护判据永不自动淘汰（protected_no_auto_retire），
    本函数不产生任何 retire/删除动作。
    """

    points = collect_points(root)
    per_criterion: dict[tuple[str, str], dict[str, Any]] = {}
    for point in points:
        try:
            report = json.loads(Path(point["report"]).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        overall_pass = report.get("verdict") == "PASS"
        for item in report.get("criteria", []) or []:
            if not isinstance(item, dict):
                continue
            key = (point["scenario_id"], str(item.get("criterion_id", "")))
            stats = per_criterion.setdefault(key, {"n": 0, "pass_count": 0, "pass_in_pass_runs": 0, "pass_runs": 0, "pass_in_fail_runs": 0, "fail_runs": 0})
            stats["n"] += 1
            passed = item.get("result") == "PASS"
            stats["pass_count"] += int(passed)
            if overall_pass:
                stats["pass_runs"] += 1
                stats["pass_in_pass_runs"] += int(passed)
            else:
                stats["fail_runs"] += 1
                stats["pass_in_fail_runs"] += int(passed)
    protected = _protected_criteria()
    rows: list[dict[str, Any]] = []
    for (scenario_id, criterion_id), stats in sorted(per_criterion.items()):
        pass_rate = stats["pass_count"] / stats["n"] if stats["n"] else None
        rate_in_pass = stats["pass_in_pass_runs"] / stats["pass_runs"] if stats["pass_runs"] else None
        rate_in_fail = stats["pass_in_fail_runs"] / stats["fail_runs"] if stats["fail_runs"] else None
        discrimination = (
            rate_in_pass - rate_in_fail if rate_in_pass is not None and rate_in_fail is not None else None
        )
        is_protected = criterion_id in protected.get(scenario_id, set())
        rows.append({
            "scenario_id": scenario_id,
            "criterion_id": criterion_id,
            "n": stats["n"],
            "pass_rate": pass_rate,
            "discrimination": discrimination,
            "protected": is_protected,
            "disposition": "protected_no_auto_retire" if is_protected else "descriptive_only",
        })
    return {
        "mode": "descriptive",
        "note": "判据体检仅描述（通过率/区分度），不自动淘汰任何判据；受保护判据永不自动淘汰。",
        "criteria": rows,
    }


def _protected_criteria() -> dict[str, set[str]]:
    """从场景包 rubric 收集受保护判据（仓库 fixture 优先，其次外置状态根）。"""

    bases = [ROOT / "tests" / "fixtures" / "benchmark-scenarios"]
    override = os.environ.get("LH_LEGAL_STATE_ROOT")
    if override:
        bases.append(Path(override).expanduser().resolve() / "benchmark" / "scenarios")
    protected: dict[str, set[str]] = {}
    for base in bases:
        if not base.is_dir():
            continue
        for package_dir in sorted(base.iterdir()):
            package_path = package_dir / "package.json"
            if not package_path.is_file():
                continue
            try:
                package = json.loads(package_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            scenario_id = str(package.get("scenario_id", package_dir.name))
            ids = {
                str(item.get("criterion_id", ""))
                for item in package.get("rubric", []) or []
                if isinstance(item, dict) and item.get("protected") is True
            }
            protected.setdefault(scenario_id, set()).update(ids)
    return protected


def run(root: Path | None = None, write_alerts: bool = True) -> dict[str, Any]:
    result = analyze(root)
    if not result.get("descriptive_only", True) and result.get("out_of_control") and write_alerts:
        envelope = alert_envelope(result)
        result["alert_written_to"] = append_alert(root, envelope).as_posix()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark drift monitor (descriptive <25, SPC >=25)")
    parser.add_argument("--state-root", default=None, help="Override external state root")
    parser.add_argument("--no-write", action="store_true", help="Do not append alerts to repair-timeline.json")
    args = parser.parse_args(argv)
    result = run(Path(args.state_root) if args.state_root else None, write_alerts=not args.no_write)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
