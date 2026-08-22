#!/usr/bin/env python3
"""Archive legacy template/expression surfaces before S6 terminal deletion."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIXES = (
    "templates/", "profile/expression/", "profile/library/known-issues/",
    "tools/workflow-tools/expression/", "tests/test_style_",
)
EXACT = {"docs/template-protocol.md"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt-copy", type=Path, required=True)
    args = parser.parse_args()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")
    paths = sorted(path for path in tracked if path and (path in EXACT or any(path.startswith(prefix) for prefix in PREFIXES)))
    entries = [{"path": path, "bytes": (ROOT / path).stat().st_size, "sha256": sha256(ROOT / path)} for path in paths]
    inventory = hashlib.sha256(("\n".join(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in entries) + "\n").encode()).hexdigest()
    state_root = Path(os.environ.get("LH_LEGAL_STATE_ROOT", str(Path.home() / ".workbuddy/state/legal-harness"))).resolve()
    archive = state_root / "s6-legacy-content" / f"{head[:12]}-{inventory[:12]}"
    files_root = archive / "files"
    if archive.exists():
        raise SystemExit(f"archive_exists_refused:{archive}")
    for entry in entries:
        source = ROOT / entry["path"]
        target = files_root / entry["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if target.stat().st_size != entry["bytes"] or sha256(target) != entry["sha256"]:
            raise SystemExit(f"archive_verification_failed:{entry['path']}")
    manifest = {"schema_version": "1.0", "source_head": head, "inventory_sha256": inventory, "entries": entries}
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (archive / "manifest.json").write_bytes(manifest_bytes)
    receipt = {
        "schema_version": "1.0", "source_head": head, "source_count": len(entries),
        "snapshot_verified_count": len(entries), "inventory_sha256": inventory,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(), "archive": str(archive),
        "created_at": datetime.now(UTC).isoformat(),
        "reason": "legacy Markdown templates and automatic expression surfaces are not production Word/corpus evidence",
    }
    receipt_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (archive / "receipt.json").write_bytes(receipt_bytes)
    args.receipt_copy.parent.mkdir(parents=True, exist_ok=True)
    args.receipt_copy.write_bytes(receipt_bytes)
    print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
