#!/usr/bin/env python3
"""Read-only proof that retired WorkBuddy automation writers remain absent."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
POLICY_FIELDS = frozenset({"schema_version", "retired_automations", "required_invariants"})
REQUIRED_INVARIANTS = frozenset({
    "no_effective_active_row", "no_schedule", "no_full_access", "no_running_runtime",
})


class AutomationRetirementRejected(RuntimeError):
    pass


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def _environment_file(environment_name: str, default: Path) -> Path:
    raw = os.environ.get(environment_name)
    if raw is None:
        return default.resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise AutomationRetirementRejected(
            f"explicit_environment_path_not_absolute:{environment_name}"
        )
    if _has_link_component(candidate):
        raise AutomationRetirementRejected(
            f"explicit_environment_symlink_forbidden:{environment_name}"
        )
    if not candidate.is_file():
        raise AutomationRetirementRejected(
            f"explicit_environment_file_invalid:{environment_name}"
        )
    return candidate.resolve(strict=True)


def load_policy(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise AutomationRetirementRejected("automation_retirement_policy_missing_or_invalid")
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AutomationRetirementRejected("automation_retirement_policy_missing_or_invalid") from error
    if not isinstance(policy, dict) or set(policy) != POLICY_FIELDS or policy["schema_version"] != "1.0":
        raise AutomationRetirementRejected("automation_retirement_policy_fields_not_closed")
    if set(policy["required_invariants"]) != REQUIRED_INVARIANTS:
        raise AutomationRetirementRejected("automation_retirement_invariants_drift")
    rows = policy["retired_automations"]
    if not isinstance(rows, list) or not rows or any(set(row) != {"id", "name"} for row in rows):
        raise AutomationRetirementRejected("retired_automation_identity_invalid")
    return policy


def verify_retired_automations(policy_path: Path, database_path: Path) -> dict[str, Any]:
    policy = load_policy(policy_path)
    if database_path.is_symlink() or not database_path.is_file():
        raise AutomationRetirementRejected("automation_database_missing")
    database_path = database_path.resolve(strict=True)
    counts = {name: 0 for name in REQUIRED_INVARIANTS}
    try:
        connection = sqlite3.connect("file:" + database_path.resolve().as_posix() + "?mode=ro", uri=True)
        for identity in policy["retired_automations"]:
            parameters = (identity["id"], identity["name"])
            base = "(id = ? OR name = ?) AND deleted_at IS NULL"
            counts["no_effective_active_row"] += int(connection.execute(
                f"SELECT COUNT(*) FROM automations WHERE {base} AND status = 'ACTIVE'", parameters,
            ).fetchone()[0])
            counts["no_schedule"] += int(connection.execute(
                f"SELECT COUNT(*) FROM automations WHERE {base} AND next_run_at IS NOT NULL", parameters,
            ).fetchone()[0])
            counts["no_full_access"] += int(connection.execute(
                f"SELECT COUNT(*) FROM automations WHERE {base} AND permission_mode = 'fullAccess'", parameters,
            ).fetchone()[0])
            counts["no_running_runtime"] += int(connection.execute(
                "SELECT COUNT(*) FROM automation_runtime_state WHERE automation_id = ? AND running != 0",
                (identity["id"],),
            ).fetchone()[0])
    except (OSError, sqlite3.DatabaseError, TypeError, ValueError) as error:
        raise AutomationRetirementRejected("automation_database_invalid") from error
    finally:
        if "connection" in locals():
            connection.close()
    violations = sorted(name for name, count in counts.items() if count)
    if violations:
        raise AutomationRetirementRejected("retired_automation_effective:" + ",".join(violations))
    return {
        "status": "PASS", "policy": policy_path.resolve().as_posix(),
        "database": database_path.resolve().as_posix(), "retired_count": len(policy["retired_automations"]),
        "violation_counts": counts,
    }


def enforce_retirement() -> dict[str, Any]:
    policy = _environment_file(
        "LH_AUTOMATION_RETIREMENT_POLICY", ROOT / "rules/automation-retirement-policy.json",
    )
    database = _environment_file(
        "LH_WORKBUDDY_DB", Path.home() / ".workbuddy/workbuddy.db",
    )
    return verify_retired_automations(policy, database)
