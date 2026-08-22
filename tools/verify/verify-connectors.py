#!/usr/bin/env python3
"""Verify the only public entry and its closed downstream connectors."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.workbuddy_yaml import safe_load  # noqa: E402


def frontmatter(path: Path) -> dict[str, object]:
    match = re.match(r"^---\s*\n(.*?)\n---", path.read_text(encoding="utf-8"), re.DOTALL)
    if not match:
        raise ValueError(f"frontmatter_missing:{path}")
    value = safe_load(match.group(1))
    if not isinstance(value, dict):
        raise ValueError(f"frontmatter_invalid:{path}")
    return value


def main() -> int:
    errors: list[str] = []
    entry = frontmatter(ROOT / "skills/legal-harness/ENTRY_CONTRACT.md")
    if entry.get("connectors") != {
        "upstream": ["user"],
        "downstream": ["core-application-service", "legal-harness-host-broker"],
    }:
        errors.append("public_entry_connectors_invalid")
    if len(list((ROOT / "commands").glob("*.md"))) != 1:
        errors.append("public_command_count_invalid")
    if (ROOT / "skills/legal-harness/SKILL.md").exists() or (ROOT / "SKILL.md").exists():
        errors.append("public_skill_surface_present")
    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        return 1
    print("[OK] one Command, one ApplicationService connector, no public Skill bridge")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
