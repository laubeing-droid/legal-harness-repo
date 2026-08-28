#!/usr/bin/env python3
"""Verify contract generators are deterministic: two consecutive runs, no diff."""

from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATORS = ["tools/contracts/generate_contracts.py", "tools/contracts/generate_contract_set_manifest.py"]
WATCHED = [
    "tools/workflow-tools/harness/generated_contracts.py",
    "tools/workflow-tools/harness/generated-contracts.ts",
    "rules/generated/mode-output-target-interaction-matrix.json",
    "rules/generated/role-hook-policy.json",
    "rules/generated/role-tool-policy.json",
    "rules/contracts/contract-set-manifest.json",
    "rules/contracts",
    "rules/role-contracts",
    "agents",
]


def snapshot() -> dict[str, str]:
    import json

    state: dict[str, str] = {}
    for watched in WATCHED:
        path = ROOT / watched
        if path.is_file():
            state[watched] = hashlib.sha256(path.read_bytes()).hexdigest()
        elif path.is_dir():
            for child in sorted(path.rglob("*.json")):
                state[child.relative_to(ROOT).as_posix()] = hashlib.sha256(child.read_bytes()).hexdigest()
    return state


def run_generator(script: str) -> None:
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / script)], cwd=ROOT, capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"[FAIL] generator failed: {script}: {result.stderr.strip()}")
        raise SystemExit(1)


def main() -> int:
    run_generator(GENERATORS[0])
    run_generator(GENERATORS[1])
    first = snapshot()
    run_generator(GENERATORS[0])
    run_generator(GENERATORS[1])
    second = snapshot()
    if first != second:
        drifted = sorted(set(first) | set(second))
        for name in drifted:
            if first.get(name) != second.get(name):
                print(f"[FAIL] non-deterministic output: {name}")
        return 1
    print(f"[OK] generators deterministic: {len(first)} generated files, two-run diff clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
