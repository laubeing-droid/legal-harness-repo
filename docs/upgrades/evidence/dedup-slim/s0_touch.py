#!/usr/bin/env python3
"""D-line S0 disposition maintenance (plan 20260906 §5).

Surgical row update for docs/upgrades/20260822-s0-current-disposition.jsonl:
changed tracked files get fresh index-blob bytes/sha256, added tracked files get
a new row (documentation disposition for docs/**), deleted files drop their row.
Never rebuilds the host probe. Writes LF bytes only.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DISPOSITION = ROOT / "docs/upgrades/20260822-s0-current-disposition.jsonl"
BUILDER = ROOT / "tools/inventory/build_s0_fact_freeze.py"

DOC_ROW = {
    "action": "rewrite",
    "consumer": "operators and engineers",
    "owner": "governance",
    "reason": "active documentation must state current facts only",
    "validation": "documentation drift gate",
}


def load_builder():
    spec = importlib.util.spec_from_file_location("s0_builder", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    builder = load_builder()
    index = builder.git_index(ROOT)
    digests = builder.git_blob_digests(ROOT, (oid for _, oid in index.values()))

    rows: dict[str, dict] = {}
    order: list[str] = []
    for raw in DISPOSITION.read_bytes().split(b"\n"):
        if raw.strip():
            row = json.loads(raw.decode("utf-8"))
            rows[row["path"]] = row
            order.append(row["path"])

    changed, added, removed = [], [], []
    for path, (mode, oid) in sorted(index.items()):
        size, digest = digests[oid]
        row = rows.get(path)
        if row is None:
            added.append(path)
            row = {
                "bytes": size,
                "categories": ["tracked"],
                "disposition": dict(DOC_ROW),
                "generated": False,
                "git_mode": mode,
                "path": path,
                "sha256": digest,
            }
            rows[path] = row
            order.append(path)
        elif path.startswith("docs/upgrades/20260822-s0-current-"):
            continue  # self-describing outputs: bytes=0 sha256=null stay frozen
        elif row["bytes"] != size or row["sha256"] != digest or row["git_mode"] != mode:
            changed.append(path)
            row["bytes"] = size
            row["sha256"] = digest
            row["git_mode"] = mode

    tracked_in_file = {p for p in rows if "tracked" in rows[p]["categories"]}
    for path in sorted(tracked_in_file - set(index)):
        removed.append(path)
        del rows[path]
        order.remove(path)

    out = b"\n".join(
        json.dumps(rows[p], ensure_ascii=False, sort_keys=True).encode("utf-8") for p in sorted(order)
    ) + b"\n"
    DISPOSITION.write_bytes(out)

    summary_path = ROOT / "docs/upgrades/20260822-s0-current-summary.json"
    summary = json.loads(summary_path.read_bytes().decode("utf-8"))
    summary["asset_entries"] = len(rows)
    for category in ("tracked", "generated", "ignored"):
        summary.setdefault("category_counts", {})[category] = sum(
            1 for row in rows.values() if category in row["categories"]
        )
    summary["action_counts"] = dict(sorted(
        (action, sum(1 for row in rows.values() if row["disposition"]["action"] == action))
        for action in {row["disposition"]["action"] for row in rows.values()}
    ))
    summary_path.write_bytes(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    )

    print(f"s0_touch: changed={len(changed)} added={len(added)} removed={len(removed)}")
    for label, items in (("changed", changed), ("added", added), ("removed", removed)):
        for path in items:
            print(f"  {label}: {path}")
    check = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools/verify/verify-s0-fact-freeze.py")],
        cwd=ROOT,
    )
    return check.returncode


if __name__ == "__main__":
    sys.exit(main())
