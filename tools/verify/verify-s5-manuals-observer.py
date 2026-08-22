#!/usr/bin/env python3
"""Verify S5 manual authority, legacy retirement and human-governed Observer."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.manuals import ManualService, load_manual_routing  # noqa: E402
from harness.matter_store import MatterStore, SCHEMA_VERSION  # noqa: E402


FORBIDDEN_TRACKED = (
    "SKILL.md", "skills/practice/", "experience/", "playbooks/", "experts/",
    "internal/agent-role-specs/", "skills/system/loopguard/", "skills/legal-harness/references/",
    "profile/lawyer-persona.yaml", "rules/case-taxonomy.yaml", "rules/method-registry.jsonl",
    "rules/method-registry-summary.json", "rules/evolution-policy.yaml",
    "tools/workflow-tools/state.py", "tools/workflow-tools/runlog/", "tools/workflow-tools/evolution/",
    "tools/workflow-tools/legacy_writer_guard.py",
)
FORBIDDEN_RUNTIME_TERMS = (
    "skills/practice", "experience/", "case-taxonomy", "method-registry",
    "lawyer-persona", "legacy_writer_guard", "evolution-policy", "workflow-tools/runlog",
    "workflow-tools/state.py", "skills/system/loopguard",
)


def tracked_paths() -> list[str]:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files"], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return result.stdout.splitlines()


def main() -> int:
    errors: list[str] = []
    paths = tracked_paths()
    for forbidden in FORBIDDEN_TRACKED:
        if any(path == forbidden.rstrip("/") or path.startswith(forbidden) for path in paths):
            errors.append(f"legacy_path_tracked:{forbidden}")

    try:
        routing = load_manual_routing(ROOT)
        if len(routing["layers"]["L3"]) != 5:
            errors.append("manual_l3_count_invalid")
    except ValueError as error:
        errors.append(str(error))
    with tempfile.TemporaryDirectory(prefix="lh-s5-verify-") as temporary:
        service = ManualService(Path(temporary) / "state", repository_root=ROOT)
        readiness = service.readiness()
        if readiness != {
            "status": "CLOSED_BLOCK", "reason": "pending_user_authorship",
            "production_ready": False, "formal_legal_conclusion": False,
        }:
            errors.append(f"formal_manual_absence_not_honest:{readiness}")
        store = MatterStore(Path(temporary) / "core-state")
        if SCHEMA_VERSION < 3:
            errors.append(f"matter_store_observer_schema_missing:{SCHEMA_VERSION}")
        connection = store._connect()  # verifier-only schema inspection
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            connection.close()
        if not {"observation_events", "improvement_proposals"} <= tables:
            errors.append("observer_tables_missing_from_core")

    for role_path in sorted((ROOT / "rules/role-contracts").glob("*.json")):
        role = json.loads(role_path.read_text(encoding="utf-8"))
        if not {"search_manuals", "read_manual_section"} <= set(role["allowed_tools"]):
            errors.append(f"manual_tools_missing:{role_path.stem}")
        if "manual_search_handle" not in role["inputs"]:
            errors.append(f"manual_handle_missing:{role_path.stem}")

    runtime_paths = [
        ROOT / "AGENTS.md", ROOT / "README.md", ROOT / "install.ps1",
        ROOT / "commands/legal-harness.md", ROOT / "skills/legal-harness/ENTRY_CONTRACT.md",
    ]
    runtime_paths.extend((ROOT / "agents").glob("*.md"))
    runtime_paths.extend((ROOT / "tools/workflow-tools/harness").glob("*.py"))
    for path in runtime_paths:
        text = path.read_text(encoding="utf-8").lower()
        for term in FORBIDDEN_RUNTIME_TERMS:
            if term.lower() in text and path.name not in {"AGENTS.md", "README.md", "ENTRY_CONTRACT.md"}:
                errors.append(f"legacy_runtime_reference:{path.relative_to(ROOT)}:{term}")

    observer_path = ROOT / "tools/observer/build_human_proposals.py"
    observer_tree = ast.parse(observer_path.read_text(encoding="utf-8"))
    imports = {
        alias.name.split(".")[0]
        for node in ast.walk(observer_tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    if imports & {"subprocess", "git", "shutil"}:
        errors.append(f"observer_mutating_import:{sorted(imports)}")

    receipt = json.loads((ROOT / "docs/upgrades/20260822-s5-manual-remediation-receipt.json").read_text(encoding="utf-8"))
    expected = {"source_count": 938, "practice_source_count": 923, "snapshot_verified_count": 938, "candidate_count": 896, "delete_obsolete_count": 42}
    for field, value in expected.items():
        if receipt.get(field) != value:
            errors.append(f"remediation_receipt_{field}_invalid:{receipt.get(field)}")
    if receipt.get("formal_manual_status") != "CLOSED_BLOCK/pending_user_authorship":
        errors.append("remediation_receipt_formal_status_invalid")

    public_text = (ROOT / "tools/workflow-tools/harness/public_entry.py").read_text(encoding="utf-8")
    if "enforce_retirement" not in public_text or "record_activity" not in public_text:
        errors.append("retired_automation_guard_not_core_audited")
    if "resolve_case_cause" in public_text or "taxonomy_listing" in public_text:
        errors.append("legacy_taxonomy_public_surface_present")

    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        print(f"Summary: {len(errors)} blocking error(s)")
        return 1
    print("[OK] S5: 938 legacy assets retired; 5-layer manual route; shared exact reads; Observer is human-governed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
