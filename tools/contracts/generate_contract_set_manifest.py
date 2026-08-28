#!/usr/bin/env python3
"""Deterministic Contract Set Manifest generator (unified v3 U1).

Walks every contract source root, records exact sha256/bytes per file and the
generating command set. Output is UTF-8, stable-ordered, contains no timestamp
and no absolute paths; running twice produces identical bytes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_ROOTS = [
    ROOT / "rules/contracts",
    ROOT / "rules/role-contracts",
    ROOT / "rules/generated",
]
SCHEMA_SUFFIXES = {".json"}
MANIFEST_PATH = ROOT / "rules/contracts/contract-set-manifest.json"
SELF_PATH = MANIFEST_PATH.relative_to(ROOT).as_posix()


def digest(path: Path) -> tuple[int, str]:
    raw = path.read_bytes()
    return len(raw), hashlib.sha256(raw).hexdigest()


def collect() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for root in CONTRACT_ROOTS:
        for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(ROOT).as_posix().encode("utf-8")):
            if not path.is_file() or path.suffix not in SCHEMA_SUFFIXES:
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative == SELF_PATH:
                continue
            size, sha256 = digest(path)
            rows.append({"path": relative, "bytes": size, "sha256": sha256})
    rows.sort(key=lambda r: str(r["path"]).encode("utf-8"))
    return rows


def main() -> int:
    rows = collect()
    manifest = {
        "schema_version": "1.0",
        "description": "Unified v3 Contract Set Manifest: exact inventory of every contract source consumed by generation and verification.",
        "sources": [
            "rules/contracts/**",
            "rules/role-contracts/*.json",
            "rules/generated/*.json",
        ],
        "generators": [
            "python -B tools/contracts/generate_contracts.py",
            "python -B tools/contracts/generate_contract_set_manifest.py",
        ],
        "file_count": len(rows),
        "files": rows,
    }
    MANIFEST_PATH.write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    )
    print(f"[OK] contract set manifest: {len(rows)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
