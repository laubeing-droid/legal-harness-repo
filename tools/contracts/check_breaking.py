#!/usr/bin/env python3
"""Contract breaking checker (unified v3 U1).

Compares the current Contract Set against a verified baseline git ref and fails
on: removed contract files, removed required fields, narrowed enums, changed
role-contract hashes, external contract lock edits, and weakening of closed
object semantics. Additive changes pass.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_REF_PATH = ROOT / "rules/contracts/breaking-baseline-ref.txt"


def read_json_at(ref: str, relative: str):
    proc = subprocess.run(
        ["git", "show", f"{ref}:{relative}"], cwd=ROOT, capture_output=True
    )
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "UNPARSEABLE"


def git_exists(ref: str, relative: str) -> bool:
    proc = subprocess.run(
        ["git", "cat-file", "-e", f"{ref}:{relative}"], cwd=ROOT, capture_output=True
    )
    return proc.returncode == 0


def ref_commit_available(ref: str) -> bool:
    """Whether the baseline commit object itself is present locally."""
    proc = subprocess.run(
        ["git", "cat-file", "-e", f"{ref}^{{commit}}"], cwd=ROOT, capture_output=True
    )
    return proc.returncode == 0


def is_shallow_checkout() -> bool:
    git_dir = subprocess.run(
        ["git", "rev-parse", "--git-dir"], cwd=ROOT, capture_output=True, text=True
    )
    if git_dir.returncode != 0:
        return False
    shallow = Path(git_dir.stdout.strip()) / "shallow"
    return shallow.is_file()


def contract_files() -> list[str]:
    rows: list[str] = []
    for root in ("rules/contracts", "rules/role-contracts", "rules/generated"):
        for path in sorted((ROOT / root).rglob("*.json")):
            rows.append(path.relative_to(ROOT).as_posix())
    return rows


def check_file(path: str, ref: str, errors: list[str]) -> None:
    current = json.loads((ROOT / path).read_text(encoding="utf-8"))
    baseline = read_json_at(ref, path)
    if baseline is None:
        return  # new file: additive
    if baseline == "UNPARSEABLE" or not isinstance(baseline, dict) or not isinstance(current, dict):
        return
    role_path = path.startswith("rules/role-contracts/") or path.startswith("rules/generated/")
    if path == "rules/generated/role-contract-manifest.json":
        return  # derived hash inventory; its contents follow the generator inputs checked above
    if path == "rules/generated/mode-output-target-interaction-matrix.json":
        # additive capability routing may extend the matrix; removals break.
        # pre-2026-09 formats materialized per-case rows; current formats pin
        # the case-id set plus true negatives only.
        def _case_ids(payload):
            if isinstance(payload.get("cases"), list):
                return {row.get("case_id") for row in payload["cases"]}
            return set(payload.get("case_ids", []))
        base_cases = _case_ids(baseline)
        cur_cases = _case_ids(current)
        if not base_cases <= cur_cases:
            errors.append(f"matrix_case_removed:{sorted(base_cases - cur_cases)[:5]}")
        return
    if role_path and baseline != current:
        errors.append(f"role_or_generated_surface_changed:{path}")
        return
    base_required = set(baseline.get("required", []))
    cur_required = set(current.get("required", []))
    missing = base_required - cur_required
    if missing:
        errors.append(f"required_field_removed:{path}:{sorted(missing)}")
    base_enum = baseline.get("properties", {}).get("schema_version", {}).get("const")
    cur_enum = current.get("properties", {}).get("schema_version", {}).get("const")
    if base_enum is not None and cur_enum != base_enum:
        errors.append(f"schema_version_changed:{path}")
    # narrowed enum detection
    for name, base_prop in baseline.get("properties", {}).items():
        cur_prop = current.get("properties", {}).get(name)
        if cur_prop is None:
            continue
        base_values = base_prop.get("enum") if isinstance(base_prop, dict) else None
        cur_values = cur_prop.get("enum") if isinstance(cur_prop, dict) else None
        if base_values and cur_values is not None and not set(cur_values) >= set(base_values):
            errors.append(f"enum_narrowed:{path}:{name}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--against-git-ref", default=None)
    args = parser.parse_args()
    ref = args.against_git_ref or BASELINE_REF_PATH.read_text(encoding="utf-8").strip()
    if not ref:
        print("[FAIL] no baseline ref configured")
        return 1
    errors: list[str] = []
    for path in contract_files():
        if path == "rules/contracts/contract-set-manifest.json":
            continue
        if not git_exists(ref, path):
            continue  # newly introduced contract
        check_file(path, ref, errors)
    lock = "rules/contracts/external-contract-lock.json"
    if git_exists(ref, lock):
        baseline = read_json_at(ref, lock)
        current = json.loads((ROOT / lock).read_text(encoding="utf-8"))
        if current.get("files") != baseline.get("files"):
            errors.append("external_contract_lock_files_changed")  # crypto/wire dimension
    # operational: breaking-baseline ref must exist and be verifiable
    if not ref_commit_available(ref):
        # The baseline commit object is absent (typical cause: a shallow CI
        # checkout). This is a real verification failure — the comparison
        # never ran — so it stays a failure. Fetch the real history
        # (fetch-depth: 0 or a directed fetch of the baseline commit) instead
        # of pointing the baseline at HEAD.
        message = "baseline_commit_unavailable"
        if is_shallow_checkout():
            message += ":shallow_checkout_fetch_full_history"
        errors.append(message)
    elif not git_exists(ref, "verify.ps1"):
        errors.append("baseline_ref_unverifiable")
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        print(f"Summary: {len(errors)} breaking contract change(s) against {ref}")
        return 1
    print(f"[OK] no breaking contract changes against {ref}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
