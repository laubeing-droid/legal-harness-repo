#!/usr/bin/env python3
"""Retire benchmark scenarios when their bound law sources change (P2 联动).

用法：
- `--locator law://...`（可重复）：扫描仓库受控场景包，把判据绑定该法源的
  场景在 registry 中置为 retired，并把法源与场景退役事实写入唯一 MatterStore Activity。
- `--scenario-id SC-XXXX-NNN`（可重复）：直接退役指定场景。
- `--registry` 覆盖 registry 路径（默认仓库根 benchmark-scenarios.jsonl）。

幂等：已 retired 的场景及已记录的 target 均跳过。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "workflow-tools"))

from harness.matter_store import MatterStore  # noqa: E402

DEFAULT_REGISTRY = ROOT / "benchmark-scenarios.jsonl"
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "benchmark-scenarios"


def criterion_authority_locators(package: dict[str, Any]) -> set[str]:
    """收集场景包判据绑定的 law:// 法源定位符（authority_binding 为准）。"""

    locators: set[str] = set()
    for criterion in package.get("rubric", []) or []:
        if not isinstance(criterion, dict):
            continue
        binding = criterion.get("authority_binding")
        if isinstance(binding, dict) and str(binding.get("authority_locator", "")).startswith("law://"):
            locators.add(str(binding["authority_locator"]))
    return locators


def scenarios_bound_to(root: Path, locator: str) -> list[str]:
    """在仓库受控场景包中查找绑定指定法源的场景 ID。"""

    matched: list[str] = []
    if not root.is_dir():
        return matched
    for package_dir in sorted(root.iterdir()):
        package_path = package_dir / "package.json"
        if not package_path.is_file():
            continue
        try:
            package = json.loads(package_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if locator in criterion_authority_locators(package):
            matched.append(str(package.get("scenario_id", package_dir.name)))
    return matched


def record_retirement(store: MatterStore, target: str, reason: str, extra: dict[str, Any]) -> str:
    """Record one idempotent retirement fact in the single Core activity stream."""

    if any(row["event_type"] == "benchmark_retirement" and row["payload"].get("target") == target for row in store.activities()):
        return "skipped (already recorded)"
    store.record_activity("benchmark_retirement", {"target": target, "reason": reason, **extra})
    return "recorded"


def main() -> int:
    parser = argparse.ArgumentParser(description="Retire benchmark scenarios on law-source change")
    parser.add_argument("--locator", action="append", default=[], help="Negated law:// locator (repeatable)")
    parser.add_argument("--scenario-id", action="append", default=[], help="Scenario id to retire (repeatable)")
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY), help="Registry file path")
    parser.add_argument("--reason", default="law_source_negated", help="Retirement reason recorded in tombstones")
    args = parser.parse_args()

    locators = sorted(set(args.locator))
    direct_ids = sorted(set(args.scenario_id))
    if not locators and not direct_ids:
        print("[FAIL] provide at least one --locator or --scenario-id")
        return 1

    registry_path = Path(args.registry).expanduser().resolve()
    if not registry_path.is_file():
        print(f"[FAIL] registry missing: {registry_path}")
        return 1
    entries = [json.loads(line) for line in registry_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    state_root = Path(os.environ.get("LH_LEGAL_STATE_ROOT", Path.home() / ".workbuddy/state/legal-harness"))
    store = MatterStore(state_root)

    affected: dict[str, str] = {scenario_id: "direct" for scenario_id in direct_ids}
    for locator in locators:
        for scenario_id in scenarios_bound_to(FIXTURE_ROOT, locator):
            affected.setdefault(scenario_id, f"bound to {locator}")

    now = datetime.now(UTC).isoformat()
    retired: list[str] = []
    for entry in entries:
        scenario_id = str(entry.get("scenario_id", ""))
        cause = affected.get(scenario_id)
        if cause is None:
            continue
        if entry.get("status") == "retired":
            print(f"[SKIP] {scenario_id}: already retired ({cause})")
            continue
        entry["status"] = "retired"
        entry["retired_reason"] = args.reason
        entry["retired_cause"] = cause
        entry["retired_at"] = now
        retired.append(scenario_id)
        print(f"[RETIRE] {scenario_id}: {cause}")
        print(f"  Core activity: {record_retirement(store, scenario_id, args.reason, {'cause': cause, 'kind': 'scenario'})}")

    for locator in locators:
        print(f"[NEGATE] {locator}: {record_retirement(store, locator, args.reason, {'kind': 'law_authority'})}")
        bound = scenarios_bound_to(FIXTURE_ROOT, locator)
        if not bound:
            print(f"  no scenario currently binds {locator} (negation still recorded)")

    registry_path.write_text(
        "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
        encoding="utf-8",
    )
    print(f"Summary: {len(retired)} scenario(s) retired, {len(locators)} locator(s) negated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
