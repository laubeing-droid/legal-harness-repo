#!/usr/bin/env python3
"""Verify external sanitization contracts are exact copies protected by the lock."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTERNAL_ROOT = ROOT / "rules/contracts/external/legal-anonymizer"
LOCK_PATH = ROOT / "rules/contracts/external-contract-lock.json"


def main() -> int:
    errors: list[str] = []
    if not LOCK_PATH.is_file():
        print("[FAIL] external-contract-lock.json missing")
        return 1
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    if set(lock) != {"schema_version", "external_consumer", "source_repo", "source_commit", "import_rule", "files"}:
        errors.append("lock_fields_not_closed")
    if lock.get("source_commit") != "3669b8a40b030f0b11479fd8cd67bf1b78f9e3be":
        errors.append("lock_source_commit_unverified")
    for name, entry in sorted(lock.get("files", {}).items()):
        path = EXTERNAL_ROOT / "schemas" / name
        if not path.is_file():
            errors.append(f"locked_schema_missing:{name}")
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry.get("sha256") or len(raw) != entry.get("bytes"):
            errors.append(f"locked_schema_bytes_drift:{name}")
        try:
            schema = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            errors.append(f"locked_schema_unparseable:{name}")
            continue
        if schema.get("additionalProperties") is not False and name != "privacy-verification-receipt-v1.schema.json":
            errors.append(f"locked_schema_not_closed:{name}")
    for path in sorted((EXTERNAL_ROOT / "schemas").glob("*.schema.json")):
        if path.name not in lock.get("files", {}):
            errors.append(f"unlocked_external_schema:{path.name}")
    for path in sorted((EXTERNAL_ROOT / "public-keys").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("status") != "EXAMPLE_ONLY_NOT_A_PRODUCTION_SIGNER":
            errors.append(f"trust_root_key_not_marked_example:{path.name}")
        if "private" in json.dumps(record).lower():
            errors.append(f"trust_root_key_record_mentions_private:{path.name}")
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        print(f"Summary: {len(errors)} external contract error(s)")
        return 1
    print(f"[OK] external sanitization contracts locked: {len(lock.get('files', {}))} schemas, source {lock.get('source_commit', '')[:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
