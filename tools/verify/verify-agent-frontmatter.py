#!/usr/bin/env python3
"""Verify five generated WorkBuddy agents against RoleContract hashes."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.workbuddy_yaml import safe_load  # noqa: E402
from harness.generated_contracts import AGENT_NAMES, ROLE_CONTRACT_HASHES  # noqa: E402


def frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not match:
        raise ValueError(f"frontmatter_missing:{path}")
    value = safe_load(match.group(1))
    if not isinstance(value, dict):
        raise ValueError(f"frontmatter_invalid:{path}")
    return value


def main() -> int:
    errors: list[str] = []
    agent_paths = sorted((ROOT / "agents").glob("*.md"))
    if {path.stem for path in agent_paths} != set(AGENT_NAMES):
        errors.append("agent_identity_set_not_closed")
    for name in AGENT_NAMES:
        role_path = ROOT / f"rules/role-contracts/{name}.json"
        agent_path = ROOT / f"agents/{name}.md"
        role = json.loads(role_path.read_text(encoding="utf-8"))
        actual_hash = hashlib.sha256(role_path.read_bytes()).hexdigest()
        if actual_hash != ROLE_CONTRACT_HASHES.get(name):
            errors.append(f"role_hash_drift:{name}")
        value = frontmatter(agent_path)
        if set(value) != {"name", "description", "maxTurns", "tools"}:
            errors.append(f"agent_frontmatter_not_closed:{name}")
        if value.get("name") != name or value.get("maxTurns") != role["max_turns"]:
            errors.append(f"agent_frontmatter_mismatch:{name}")
        text = agent_path.read_text(encoding="utf-8")
        if actual_hash not in text or "GENERATED from rules/role-contracts/" not in text:
            errors.append(f"agent_generation_receipt_missing:{name}")
        if "CLAUDE_SESSION_ID" in text or "general-purpose" in text:
            errors.append(f"agent_self_attested_runtime_present:{name}")
    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        return 1
    print("[OK] 5 generated WorkBuddy Agent surfaces match RoleContract hashes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
