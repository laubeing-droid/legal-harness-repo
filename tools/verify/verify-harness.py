#!/usr/bin/env python3
"""Verify the current single-Core Harness runtime surface."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
from harness.contracts import AGENT_NAMES, load_agent_contracts  # noqa: E402


FORBIDDEN = (
    "SKILL.md", "skills/practice", "experience", "playbooks", "experts",
    "internal/agent-role-specs", "skills/system/loopguard", "tools/workflow-tools/state.py",
    "tools/workflow-tools/runlog", "tools/workflow-tools/evolution",
    "tools/workflow-tools/legacy_writer_guard.py", "rules/case-taxonomy.yaml",
    "rules/method-registry.jsonl", "rules/evolution-policy.yaml",
)


def main() -> int:
    errors: list[str] = []
    for relative in FORBIDDEN:
        if (ROOT / relative).exists():
            errors.append(f"retired_surface_present:{relative}")
    contracts = load_agent_contracts(ROOT)
    if tuple(contracts) != AGENT_NAMES or len(contracts) != 5:
        errors.append(f"agent_contract_set_invalid:{tuple(contracts)}")
    agent_files = sorted(path.stem for path in (ROOT / "agents").glob("*.md"))
    if agent_files != sorted(AGENT_NAMES):
        errors.append(f"agent_discovery_set_invalid:{agent_files}")
    for path in (ROOT / "tools/workflow-tools/harness").glob("*.py"):
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as error:
            errors.append(f"syntax:{path.name}:{error.lineno}")
    public = (ROOT / "tools/workflow-tools/harness/public_entry.py").read_text(encoding="utf-8")
    if "ApplicationService" not in public or "enforce_retirement" not in public:
        errors.append("public_entry_not_single_core")
    store = (ROOT / "tools/workflow-tools/harness/matter_store.py").read_text(encoding="utf-8")
    if (
        "SCHEMA_VERSION = 5" not in store
        or "observation_events" not in store
        or "terminal_results" not in store
        or "task_plans" not in store
        or "task_plan_decisions" not in store
        or "graph_revisions" not in store
    ):
        errors.append("matter_store_v5_contract_missing")
    ledger = ROOT / "docs/changelog-archive/external-material-source-ledger-pre-s5.jsonl"
    if not ledger.is_file():
        errors.append("historical_source_ledger_archive_missing")
    else:
        for number, line in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip() and json.loads(line).get("decision") not in {"ACCEPT", "REJECT"}:
                errors.append(f"historical_source_not_terminal:{number}")
    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        print(f"Summary: {len(errors)} blocking error(s)")
        return 1
    print("[OK] single Core, five generated identities, retired legacy runtime absent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
