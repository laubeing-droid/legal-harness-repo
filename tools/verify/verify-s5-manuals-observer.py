#!/usr/bin/env python3
"""Verify S5 production manual authority, legacy retirement and Observer."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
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
        if readiness.get("status") != "PASS" or readiness.get("document_count") != 66:
            errors.append(f"production_manual_readiness_invalid:{readiness}")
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

    coverage = json.loads((ROOT / "docs/upgrades/20260823-manuals-direct-production-coverage.json").read_text(encoding="utf-8"))
    expected = {"source_count": 938, "rewrite_count": 896, "obsolete_count": 42, "manual_count": 66, "unaccounted_count": 0}
    for field, value in expected.items():
        if coverage.get(field) != value:
            errors.append(f"direct_production_{field}_invalid:{coverage.get(field)}")
    rows = coverage.get("coverage", [])
    if len(rows) != 938 or sum(row.get("outcome") == "excluded" for row in rows) != 42:
        errors.append("direct_production_coverage_not_closed")
    source_paths = [row.get("source_path") for row in rows]
    if len(set(source_paths)) != 938:
        errors.append("direct_production_source_paths_not_unique")
    rewrite_rows = [row for row in rows if row.get("outcome") != "excluded"]
    if len(rewrite_rows) != 896:
        errors.append("direct_production_rewrite_rows_invalid")
    for row in rewrite_rows:
        if row.get("content_units_considered", 0) <= 0 and row.get("no_reusable_content_reason") != "machine_wrapper_only":
            errors.append(f"direct_production_source_not_considered:{row.get('source_path')}")
    manuals = {
        path.relative_to(ROOT).as_posix(): path
        for path in (ROOT / "manuals").rglob("*.md")
    }
    if set(coverage.get("manual_hashes", {})) != set(manuals):
        errors.append("direct_production_manual_set_drift")
    actual_hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in manuals.items()}
    if coverage.get("manual_hashes") != actual_hashes:
        errors.append("direct_production_manual_hash_drift")
    for row in rewrite_rows:
        if row.get("manual_sha256") != actual_hashes.get(row.get("manual_path")):
            errors.append(f"direct_production_row_hash_drift:{row.get('source_path')}")
    heading_signatures: set[tuple[str, ...]] = set()
    repeated_lines: Counter[str] = Counter()
    for path in manuals.values():
        text = path.read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines()]
        heading_signatures.add(tuple(line for line in lines if line.startswith("## ")))
        substantial = [line for line in lines if len(line) >= 24 and not line.startswith("#")]
        if len(substantial) != len(set(substantial)):
            errors.append(f"production_manual_duplicate_prose:{path.relative_to(ROOT).as_posix()}")
        repeated_lines.update(set(substantial))
    if len(heading_signatures) < 8:
        errors.append(f"production_manual_heading_templates:{len(heading_signatures)}")
    stock = [line for line, count in repeated_lines.items() if count > len(manuals) // 3]
    if stock:
        errors.append(f"production_manual_stock_prose:{len(stock)}")
    allowlist = json.loads((ROOT / "rules/package-allowlist.json").read_text(encoding="utf-8"))
    allowed_manuals = {path for path in allowlist["exact_files"] if path.startswith("manuals/")}
    if allowed_manuals != set(manuals):
        errors.append("package_manual_allowlist_not_exact")

    public_text = (ROOT / "tools/workflow-tools/harness/public_entry.py").read_text(encoding="utf-8")
    if "enforce_retirement" not in public_text or "record_activity" not in public_text:
        errors.append("retired_automation_guard_not_core_audited")
    if "resolve_case_cause" in public_text or "taxonomy_listing" in public_text:
        errors.append("legacy_taxonomy_public_surface_present")
    if "--search-manuals-json" not in public_text or "--read-manual-section-json" not in public_text:
        errors.append("manual_public_cli_surface_missing")

    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        print(f"Summary: {len(errors)} blocking error(s)")
        return 1
    print("[OK] S5: 938 sources closed into 66 production manuals; exact search/read and Observer verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
