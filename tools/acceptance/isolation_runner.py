#!/usr/bin/env python3
"""Prepare a sealed isolated WorkBuddy rehearsal and emit honest PRE reports."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GATE_IDS = ["G-1", *[f"WB-{index}" for index in range(11)], *[f"G{index}" for index in range(10)]]
MODES = ["FULL_CASE", "TARGETED_ISSUE", "FAST_DELIVERY", "RECOVER_RUN"]
OUTPUTS = ["fact_inventory", "legal_research", "material_analysis", "formal_document"]
ROLES = ["case-conductor", "intake-evidence-agent", "legal-research-agent", "drafting-agent", "adversarial-review-agent"]


class IsolationError(RuntimeError):
    pass


def canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_snapshot(root: Path) -> dict[str, Any]:
    root = root.resolve()
    rows: list[dict[str, object]] = []
    if root.exists():
        for current, directories, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            directories[:] = sorted(name for name in directories if not (current_path / name).is_symlink())
            for name in sorted(files):
                path = current_path / name
                relative = path.relative_to(root).as_posix()
                if path.is_symlink():
                    rows.append({"path": relative, "kind": "symlink", "target": os.readlink(path)})
                else:
                    try:
                        rows.append({"path": relative, "kind": "file", "bytes": path.stat().st_size, "sha256": file_digest(path)})
                    except (PermissionError, OSError) as exc:
                        size = path.stat().st_size if path.exists() else None
                        rows.append({"path": relative, "kind": "unreadable", "bytes": size, "error": type(exc).__name__})
    unreadable = [row["path"] for row in rows if row["kind"] == "unreadable"]
    return {"root": str(root), "entries": rows, "tree_sha256": digest(rows), "complete": not unreadable, "unreadable_paths": unreadable}


def _validate_roots(default_root: Path, isolation_root: Path) -> dict[str, Path]:
    default_root = default_root.resolve(); isolation_root = isolation_root.resolve()
    if isolation_root == default_root or default_root in isolation_root.parents or isolation_root in default_root.parents:
        raise IsolationError("isolation root and default profile must be disjoint")
    roots = {
        "CODEBUDDY_CONFIG_DIR": isolation_root / "codebuddy-config",
        "WORKBUDDY_CONFIG_DIR": isolation_root / "workbuddy-config",
        "LH_LEGAL_STATE_ROOT": isolation_root / "state",
        "WORKSPACE_ROOT": isolation_root / "workspace",
        "TRANSCRIPT_ROOT": isolation_root / "transcripts",
        "REPORT_ROOT": isolation_root / "reports",
    }
    resolved = [path.resolve() for path in roots.values()]
    if len(set(resolved)) != len(resolved):
        raise IsolationError("isolated roots must be distinct")
    return roots


def run_probe(default_root: Path, isolation_root: Path, host_probe_path: Path, release_envelope_hash: str) -> dict[str, Any]:
    if len(release_envelope_hash) != 64:
        raise IsolationError("release envelope hash required")
    host_probe = json.loads(host_probe_path.read_bytes())
    qualified = host_probe.get("host_status") == "QUALIFIED" and host_probe.get("live") is True
    roots = _validate_roots(default_root, isolation_root)
    before = tree_snapshot(default_root)
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=False)
    coverage = {
        "modes": MODES, "outputs": OUTPUTS, "roles": ROLES,
        "interaction_modes": ["GUIDED", "RUN_TO_COMPLETE"],
        "status": "READY_TO_RUN" if qualified else "CLOSED_BLOCK",
        "reason": None if qualified else "no_qualified_workbuddy_host",
    }
    report_root = roots["REPORT_ROOT"]
    reports = []
    for gate_id in GATE_IDS:
        report = {
            "schema_version": "1.0", "gate_id": gate_id, "phase": "PRE", "status": "CLOSED_BLOCK",
            "skip_allowed": False, "release_envelope_hash": release_envelope_hash,
            "evidence_hashes": [file_digest(host_probe_path)],
            "reason": "isolated_host_rehearsal_not_run/no_qualified_workbuddy_host",
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
        }
        path = report_root / f"PRE-{gate_id}.json"; path.write_bytes(canonical(report)); reports.append({"path": str(path), "sha256": file_digest(path)})
    after = tree_snapshot(default_root)
    if before["tree_sha256"] != after["tree_sha256"]:
        raise IsolationError("default WorkBuddy profile changed during isolated probe")
    fully_unchanged = bool(before["complete"] and after["complete"])
    receipt = {
        "schema_version": "1.0", "status": "CLOSED_BLOCK" if not qualified else "READY_TO_RUN",
        "release_envelope_hash": release_envelope_hash, "default_profile_before_sha256": before["tree_sha256"],
        "default_profile_after_sha256": after["tree_sha256"], "default_profile_unchanged": fully_unchanged,
        "default_profile_hash_complete": fully_unchanged,
        "default_profile_unreadable_paths": sorted(set(before["unreadable_paths"] + after["unreadable_paths"])),
        "isolated_roots": {name: str(path) for name, path in roots.items()}, "coverage": coverage,
        "gate_reports": reports, "host_probe_sha256": file_digest(host_probe_path),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    receipt_path = report_root / "isolated-profile-receipt.json"; receipt_path.write_bytes(canonical(receipt))
    return {**receipt, "receipt_path": str(receipt_path), "receipt_sha256": file_digest(receipt_path)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--default-root", type=Path, required=True); parser.add_argument("--isolation-root", type=Path, required=True)
    parser.add_argument("--host-probe", type=Path, required=True); parser.add_argument("--release-envelope-hash", required=True)
    args = parser.parse_args(); receipt = run_probe(args.default_root, args.isolation_root, args.host_probe, args.release_envelope_hash)
    print(canonical(receipt).decode("utf-8"), end=""); return 0


if __name__ == "__main__":
    raise SystemExit(main())
