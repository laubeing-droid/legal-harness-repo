"""Hermetic fixture for the automation-retirement guard (CI-safe public entry).

``public_entry.service`` enforces the retirement invariants against a
WorkBuddy database. Developer machines carry the real ``~/.workbuddy``
database; CI runners do not. Tests that start the public entry therefore
point ``LH_WORKBUDDY_DB`` at an empty fixture database (the invariants hold
vacuously on an empty schema) and pin the policy path explicitly, so the
tests never depend on host state.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def workbuddy_guard_env(base: dict[str, str] | None, root: Path) -> dict[str, str]:
    """Create an empty WorkBuddy fixture database under ``root`` and return an
    environment mapping with the guard variables set for subprocesses."""
    database = root / "workbuddy.db"
    root.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "CREATE TABLE automations("
            "id TEXT, name TEXT, status TEXT, deleted_at TEXT, "
            "next_run_at TEXT, permission_mode TEXT)"
        )
        connection.execute(
            "CREATE TABLE automation_runtime_state(automation_id TEXT, running INTEGER)"
        )
        connection.commit()
    finally:
        connection.close()
    environment = dict(base or {})
    environment["LH_WORKBUDDY_DB"] = str(database)
    environment["LH_AUTOMATION_RETIREMENT_POLICY"] = str(
        ROOT / "rules/automation-retirement-policy.json"
    )
    return environment
