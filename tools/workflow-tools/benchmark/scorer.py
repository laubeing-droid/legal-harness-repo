"""Benchmark 评分器：判据左移投影与原子判据确定性评分。

纪律：纯确定性文本规则，无 LLM-as-judge；不接入生产路径；
评分报告只落外置状态根 `LH_LEGAL_STATE_ROOT/benchmark/reports/`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "benchmark-scenarios"
VETO_DOMAINS = {"fact", "amount", "deadline", "authority"}


def scenario_roots() -> list[Path]:
    """场景根解析：仓库受控 fixture 优先，其次外置状态根。"""

    roots = [FIXTURE_ROOT]
    override = os.environ.get("LH_LEGAL_STATE_ROOT")
    if override:
        roots.append(Path(override).expanduser().resolve() / "benchmark" / "scenarios")
    else:
        roots.append(ROOT.parent / "legal-harness-s1" / "state" / "benchmark" / "scenarios")
    return roots


def load_scenario(root: Path, scenario_id: str) -> dict[str, Any]:
    """加载场景包 package.json；场景根缺失或包缺失即 fail-closed。"""

    for base in scenario_roots() if root is None else [root]:
        package_path = base / scenario_id / "package.json"
        if package_path.is_file():
            return json.loads(package_path.read_text(encoding="utf-8"))
    raise ValueError("benchmark_scenario_missing")


def load_projection(root: Path | None, scenario_id: str) -> dict[str, Any]:
    """判据左移投影：把场景包 rubric 压缩为 run 启动期可见的最小判据面。"""

    package = load_scenario(root, scenario_id)
    return {
        "scenario_id": package["scenario_id"],
        "tier": package["tier"],
        "artifact_kind": package["expected_work_product"]["artifact_kind"],
        "criteria": [
            {
                "criterion_id": criterion["criterion_id"],
                "domain": criterion["domain"],
                "critical_domain": criterion["critical_domain"],
                "protected": bool(criterion.get("protected", False)),
            }
            for criterion in package["rubric"]
        ],
    }


def _resolve_field(product: dict[str, Any], target_field: str) -> str:
    """按点路径解析被测产物字段；列表节点以换行拼接为文本。"""

    value: Any = product
    for part in target_field.split("."):
        if isinstance(value, dict):
            value = value.get(part, "")
        else:
            return ""
    if isinstance(value, list):
        return "\n".join(
            item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            for item in value
        )
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "")


def evaluate_criterion(criterion: dict[str, Any], product: dict[str, Any]) -> bool:
    text = _resolve_field(product, str(criterion.get("target_field", "")))
    expect = criterion.get("expect") or {}
    operator = expect.get("operator")
    values = [str(item) for item in expect.get("values", [])]
    if operator == "require_all":
        return all(value in text for value in values)
    if operator == "require_any":
        return any(value in text for value in values)
    if operator == "forbid_any":
        return not any(value in text for value in values)
    if operator == "equal":
        return bool(values) and text.strip() == values[0].strip()
    return False


def score(
    root: Path | None,
    scenario_id: str,
    product: dict[str, Any],
    run_id: str | None = None,
    run_metrics: dict[str, Any] | None = None,
    gate_results: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """all-pass + 关键域规则：一票否决域任一失败即 FAIL。"""

    package = load_scenario(root, scenario_id)
    details: list[dict[str, Any]] = []
    critical_violations: list[str] = []
    for criterion in package["rubric"]:
        passed = evaluate_criterion(criterion, product)
        details.append({
            "criterion_id": criterion["criterion_id"],
            "domain": criterion["domain"],
            "critical_domain": criterion["critical_domain"],
            "target_field": criterion.get("target_field", ""),
            "result": "PASS" if passed else "FAIL",
        })
        if not passed and criterion["critical_domain"] in VETO_DOMAINS:
            critical_violations.append(criterion["criterion_id"])
    all_pass = all(item["result"] == "PASS" for item in details)
    report = {
        "schema_version": "1.0",
        "scenario_id": scenario_id,
        "tier": package["tier"],
        "run_id": run_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "verdict": "PASS" if all_pass else "FAIL",
        "all_pass": all_pass,
        "critical_violations": critical_violations,
        "criteria": details,
        "sre_signals": {
            "usable_artifact_rate": (run_metrics or {}).get("usable_artifact_rate"),
            "whole_task_block_rate": (run_metrics or {}).get("whole_task_block_rate"),
            "task_cost": (run_metrics or {}).get("task_cost"),
            "task_wall_time_ms": (run_metrics or {}).get("task_wall_time_ms"),
        },
        "gate_results": gate_results or {},
    }
    return report


def report_path(scenario_id: str, run_id: str | None) -> Path:
    override = os.environ.get("LH_LEGAL_STATE_ROOT")
    base = Path(override).expanduser().resolve() if override else ROOT.parent / "legal-harness-s1" / "state"
    digest = hashlib.sha256(f"{scenario_id}:{run_id or 'adhoc'}".encode("utf-8")).hexdigest()[:12]
    return base / "benchmark" / "reports" / scenario_id / f"report-{digest}.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic benchmark scorer (no LLM-as-judge)")
    parser.add_argument("--scenario-id", required=True)
    parser.add_argument("--product-json", required=True, type=Path)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--root", default=None, type=Path, help="Scenario root override")
    parser.add_argument("--out", default=None, type=Path)
    args = parser.parse_args(argv)
    product = json.loads(args.product_json.read_text(encoding="utf-8"))
    report = score(args.root, args.scenario_id, product, run_id=args.run_id)
    output = args.out or report_path(args.scenario_id, args.run_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "report": str(output)}, ensure_ascii=False))
    return 0 if report["verdict"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
