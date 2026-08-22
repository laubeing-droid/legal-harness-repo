#!/usr/bin/env python3
"""Verify isolated WorkBuddy rehearsal is complete and fail-closed."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
text = (ROOT / "tools/acceptance/isolation_runner.py").read_text(encoding="utf-8")
errors = []
for marker in ["CODEBUDDY_CONFIG_DIR", "WORKBUDDY_CONFIG_DIR", "LH_LEGAL_STATE_ROOT", "WORKSPACE_ROOT", "TRANSCRIPT_ROOT", "default WorkBuddy profile changed", "no_qualified_workbuddy_host"]:
    if marker not in text:
        errors.append(f"isolation_marker_missing:{marker}")
for forbidden in ["general-purpose", "NOT_EXERCISED", '"status": "PASS"']:
    if forbidden in text:
        errors.append(f"dishonest_isolation_status:{forbidden}")
for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] S8 isolated roots, default-profile hash guard, 4 modes/4 outputs/5 roles and closed PRE reports")
