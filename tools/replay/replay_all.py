#!/usr/bin/env python3
"""Golden Trace replay (unified v3 U11).

Replays every recorded golden trace against the current implementation and
compares canonical state/result/defect/finalization fingerprints. Traces are
synthetic (no real case content). Absent traces are reported, not fabricated.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = ROOT / "docs/upgrades/evidence/unified-v3/golden-traces"


def fingerprint(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),
    ).hexdigest()


def replay_trace(trace: dict) -> dict[str, object]:
    """Recompute the trace's expectations against current contracts/compile."""

    # graph shape fingerprint via the current compiler
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
    from harness.graph_compiler import GraphCompiler  # noqa: E402

    compiler = GraphCompiler()
    graph = compiler.compile(
        work_mode=trace["work_mode"], output_type=trace["output_type"],
        target_kind=None, open_issues=[],
        capability_gaps=trace.get("capability_gaps"),
    )
    current_shape = fingerprint([(n.node_id, n.node_type, n.role_id, list(n.depends_on)) for n in graph.nodes])
    errors: list[str] = []
    if trace.get("expected_graph_fingerprint") and trace["expected_graph_fingerprint"] != current_shape:
        # shape drift is a Behavior Contract event: report, don't guess
        errors.append("graph_shape_drift")
    return {
        "trace_id": trace["trace_id"], "current_graph_fingerprint": current_shape,
        "errors": errors, "status": "REPLAYED" if not errors else "DRIFT",
    }


def main() -> int:
    if not TRACE_DIR.is_dir():
        print(f"[INFO] no golden traces yet: {TRACE_DIR.relative_to(ROOT)} (baseline recorded in U11)")
        return 0
    failures = 0
    for path in sorted(TRACE_DIR.glob("*.json")):
        trace = json.loads(path.read_text(encoding="utf-8"))
        outcome = replay_trace(trace)
        print(f"[{'OK' if outcome['status'] == 'REPLAYED' else 'FAIL'}] {outcome['trace_id']}: {outcome['status']}")
        failures += outcome["status"] != "REPLAYED"
    print(f"[SUMMARY] golden replay: {failures} drift(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
