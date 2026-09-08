#!/usr/bin/env python3
"""Verify S2 single compiler, SQLite state core, CAS, and retired writers."""

from __future__ import annotations

import ast
import contextlib
import sqlite3
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tools/workflow-tools/harness"
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.matter_store import MatterStore  # noqa: E402


RETIRED = (
    "graph.py", "run_chain.py", "legacy_recovery.py", "lifecycle.py", "cockpit.py",
    "v2/batches.py", "v2/matter.py", "v2/recovery.py", "v2/stoploss.py", "v2/wiring.py",
)
FORBIDDEN_SYMBOLS = {"compile_graph", "compile_graph_v2", "prepare_v2", "CapabilityBatch"}


def main() -> int:
    errors: list[str] = []
    for relative in RETIRED:
        if (HARNESS / relative).exists():
            errors.append(f"retired_runtime_present:{relative}")
    compiler_classes = 0
    core_files = list(HARNESS.rglob("*.py")) + [
        ROOT / "src/legal_harness/orchestration/graph_compiler.py",
    ]
    for path in core_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name == "GraphCompiler":
                    compiler_classes += 1
                if node.name in FORBIDDEN_SYMBOLS:
                    errors.append(f"retired_symbol:{path.relative_to(ROOT)}:{node.name}")
    if compiler_classes != 1:
        errors.append(f"graph_compiler_count:{compiler_classes}")
    entry = (HARNESS / "public_entry.py").read_text(encoding="utf-8")
    composition = (ROOT / "targets/workbuddy/composition.py").read_text(encoding="utf-8")
    boundary_terms = ("prepare_v2", "migrate_legacy", "harness.lifecycle")
    if any(term in entry for term in boundary_terms) or "build_application" not in entry:
        errors.append("public_entry_not_s2_application_boundary")
    if "ApplicationService" not in composition:
        errors.append("workbuddy_target_composition_missing_core")
    generated = (ROOT / "src/legal_harness/contracts/generated_contracts.py").read_text(encoding="utf-8")
    if "LEGACY_RUNTIME" in generated:
        errors.append("legacy_runtime_contract_generated")
    store_source = (ROOT / "src/legal_harness/state/matter_store.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "src/legal_harness/orchestration/graph_compiler.py").read_text(encoding="utf-8")
    application_source = (ROOT / "src/legal_harness/application/service.py").read_text(encoding="utf-8")
    for marker in (
        "node_result_required_outputs_mismatch", "artifact_refs_for_node_output",
        "_propose_expansion_task_plan_tx", "after_task_plan",
        "terminal_authoritative_open_gaps_omitted", "human_decision_receipts",
        "human_decision_fields_not_closed", "human_decision_already_consumed",
        "defect_fix_proof_required",
    ):
        if marker not in store_source:
            errors.append(f"s2_runtime_gate_missing:{marker}")
    for marker in ("RULE_ISSUE", "approved_task_issue_binding_invalid"):
        if marker not in graph_source:
            errors.append(f"dynamic_law_branch_gate_missing:{marker}")
    for marker in (
        # SPLIT-LOCAL-3: no activation/readiness gate remains; the service exposes
        # an honest execution mode instead and never blocks on a gate.
        "def execution_context", '"main_session"', '"host_subsession"',
        '"dispatch_ready": True', "def next_dispatch", "def evaluate_qc",
        "def finalize_nonformal", "def prepare_formal", "def commit_formal",
        "def accept_host_result", "def decide_task_plan",
    ):
        if marker not in application_source:
            errors.append(f"application_surface_missing:{marker}")
    for forbidden in (
        "_production_readiness", "_deployment_readiness", "_incident_new_task_gate",
        "_execution_gate", "record_incident", "verify_activation_state",
        "ACTIVATION_LEDGER_PATH", "PRODUCTION_GATES_PATH",
    ):
        if forbidden in application_source:
            errors.append(f"retired_gate_symbol_present:{forbidden}")
    with tempfile.TemporaryDirectory(prefix="lh-s2-verify-") as temporary:
        store = MatterStore(Path(temporary))
        report = store.integrity_check()
        if not report["ok"] or report["journal_mode"].lower() != "wal":
            errors.append(f"matter_store_integrity:{report}")
        with contextlib.closing(sqlite3.connect(store.database_path)) as connection:
            strict = {row[1]: row[5] for row in connection.execute("PRAGMA table_list")}
        for table in (
            "matters", "runs", "graph_nodes", "activities", "attempt_counts", "node_results",
            "human_decision_receipts",
        ):
            if strict.get(table) != 1:
                errors.append(f"table_not_strict:{table}")
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[PASS] S2 single compiler, WAL MatterStore, CAS, and retirement gates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
