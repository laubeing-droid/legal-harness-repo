#!/usr/bin/env python3
"""Freeze legacy practice assets outside production before their terminal removal."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
SOURCE_PREFIXES = (
    "skills/practice/",
    "experience/",
    "playbooks/",
    "skills/system/loopguard/",
)
SOURCE_FILES = frozenset({
    "profile/lawyer-persona.yaml",
    "rules/case-taxonomy.yaml",
    "rules/method-registry.jsonl",
    "rules/method-registry-summary.json",
})


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _tracked_sources(root: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files", "-z"],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
    )
    paths = [part.decode("utf-8") for part in completed.stdout.split(b"\0") if part]
    return sorted(
        (path for path in paths if path in SOURCE_FILES or path.startswith(SOURCE_PREFIXES)),
        key=lambda value: value.encode("utf-8"),
    )


def _candidate_target(path: str) -> tuple[str, str]:
    if path.startswith("experience/"):
        filename = Path(path).name
        if filename.startswith("30-"):
            return "rewrite_into_manuals", "manuals/00-业务总则/共通办案方法/行文方法.md"
        return "rewrite_into_manuals", "manuals/00-业务总则/共通办案方法/经验候选.md"
    if path.startswith("skills/practice/60-case-causes/") and path.endswith(".md"):
        lowered = path.lower()
        if any(token in lowered for token in ("criminal", "刑")):
            layer = "20-刑事"
        elif any(token in lowered for token in ("administrative", "state-compensation", "行政", "赔偿")):
            layer = "30-行政与国家赔偿"
        elif "arbitr" in lowered or "仲裁" in path:
            layer = "40-商事仲裁与司法审查"
        elif "execution" in lowered or "执行" in path:
            layer = "50-执行"
        else:
            layer = "10-民事与商事"
        return "rewrite_into_manuals", f"manuals/{layer}/具体事项/待用户归类.md"
    if path.startswith("skills/practice/") and path.endswith(".md"):
        return "rewrite_into_manuals", "manuals/00-业务总则/共通办案方法/待用户归类.md"
    return "delete_obsolete", ""


def _headings(raw: bytes) -> list[str]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    headings = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") and stripped.lstrip("#").startswith(" "):
            heading = stripped.lstrip("#").strip()
            if heading and heading not in headings:
                headings.append(heading[:160])
    return headings[:40]


def build(root: Path, state_root: Path) -> dict[str, Any]:
    root = root.resolve()
    state_root = state_root.resolve()
    if state_root == root or root in state_root.parents:
        raise ValueError("staging_root_must_be_external_to_repository")
    paths = _tracked_sources(root)
    if len([path for path in paths if path.startswith("skills/practice/")]) != 923:
        raise ValueError("legacy_practice_denominator_changed")

    rows: list[dict[str, Any]] = []
    for relative in paths:
        source = (root / relative).resolve()
        if root not in source.parents or not source.is_file() or source.is_symlink():
            raise ValueError(f"source_path_not_regular:{relative}")
        raw = source.read_bytes()
        action, target = _candidate_target(relative)
        rows.append({
            "schema_version": "1.0",
            "source_path": relative,
            "source_sha256": _sha256(raw),
            "bytes": len(raw),
            "disposition": action,
            "suggested_manual_path": target or None,
            "candidate_status": "pending_user_authorship" if action == "rewrite_into_manuals" else "not_applicable",
            "headings": _headings(raw) if action == "rewrite_into_manuals" else [],
            "formal_runtime_reachable": False,
        })

    inventory_hash = _sha256(b"".join(_json_bytes(row) for row in rows))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    workspace = state_root / "manual-remediation" / f"legacy-{head[:12]}-{inventory_hash[:12]}"
    snapshot_root = workspace / "source-snapshot"
    workspace.mkdir(parents=True, exist_ok=True)
    marker = workspace / "receipt.json"
    if marker.exists():
        existing = json.loads(marker.read_text(encoding="utf-8"))
        if existing.get("inventory_hash") != inventory_hash:
            raise ValueError("existing_workspace_hash_conflict")

    for row in rows:
        destination = (snapshot_root / row["source_path"]).resolve()
        if snapshot_root.resolve() not in destination.parents:
            raise ValueError("snapshot_path_escape")
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = root / row["source_path"]
        if not destination.exists() or _sha256(destination.read_bytes()) != row["source_sha256"]:
            shutil.copyfile(source, destination)
        if _sha256(destination.read_bytes()) != row["source_sha256"]:
            raise OSError(f"snapshot_hash_mismatch:{row['source_path']}")

    manifest_bytes = b"".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n" for row in rows
    )
    (workspace / "disposition.jsonl").write_bytes(manifest_bytes)
    candidates = [row for row in rows if row["disposition"] == "rewrite_into_manuals"]
    candidate_payload = {
        "schema_version": "1.0",
        "status": "pending_user_authorship",
        "production_active": False,
        "formal_manuals_written": False,
        "instruction": "Review each source snapshot and author natural-language manuals; never activate this machine index directly.",
        "candidates": candidates,
    }
    (workspace / "candidate-slots.json").write_bytes(_json_bytes(candidate_payload))
    receipt = {
        "schema_version": "1.0",
        "receipt_id": f"manual-remediation-{inventory_hash[:20]}",
        "source_head": head,
        "created_at": datetime.now(UTC).isoformat(),
        "workspace": str(workspace),
        "source_count": len(rows),
        "practice_source_count": sum(path.startswith("skills/practice/") for path in paths),
        "candidate_count": len(candidates),
        "delete_obsolete_count": len(rows) - len(candidates),
        "snapshot_verified_count": len(rows),
        "inventory_hash": inventory_hash,
        "disposition_sha256": _sha256(manifest_bytes),
        "candidate_slots_sha256": _sha256(_json_bytes(candidate_payload)),
        "formal_manual_status": "CLOSED_BLOCK/pending_user_authorship",
        "recoverability": "exact bytes retained in external snapshot and source Git commit",
    }
    marker.write_bytes(_json_bytes(receipt))
    return {"receipt": receipt, "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--receipt-copy", type=Path)
    args = parser.parse_args()
    configured = args.state_root or Path(os.environ.get("LH_LEGAL_STATE_ROOT", Path.home() / ".workbuddy/state/legal-harness"))
    result = build(args.repo_root, configured)
    if args.receipt_copy:
        args.receipt_copy.write_bytes(_json_bytes(result["receipt"]))
    print(json.dumps(result["receipt"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
