#!/usr/bin/env python3
"""Route-1 H18: the joint acceptance version tuple, recorded per run.

Prints one JSON object binding this repo's identity to the contract and
schema generations it speaks. A joint acceptance run that cannot produce a
matching tuple (BC35) is refused instead of stitched together from different
executions. Job, skip and error stay distinct: the script exits 0 on success
and 1 with an explicit ``error`` when a component cannot be read.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE_CONTRACT = "jc-harness-local/1"
BUSINESS_CAPABILITY = "jc-business-root/1"


def git_head() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError("git_head_unavailable")
    return proc.stdout.strip()


def main() -> int:
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from legal_harness.state.matter_store import SCHEMA_VERSION
        from legal_harness.integrations.jc_adapter import JC_CONTRACT_VERSION

        if JC_CONTRACT_VERSION != BRIDGE_CONTRACT:
            raise RuntimeError("bridge_contract_version_mismatch")
        external_lock = json.loads(
            (ROOT / "rules/contracts/external-contract-lock.json").read_text(encoding="utf-8"),
        )
        tuple_report = {
            "schema": "harness-version-tuple/1",
            "harness": {
                "commit": git_head(),
                "store_schema_version": SCHEMA_VERSION,
                "jc_contract_version": JC_CONTRACT_VERSION,
                "business_capability": BUSINESS_CAPABILITY,
                "declared_deployed": False,
            },
            "external_contract_lock_files": sorted(
                external_lock.get("files", {}).keys()
                if isinstance(external_lock.get("files"), dict)
                else external_lock.get("files", []),
            ),
            "note": (
                "business_capability is declared consumer-side support; the "
                "connected JC must declare it too before any business run "
                "counts as executed (BC10/BC35)"
            ),
        }
        tuple_report["tuple_sha256"] = hashlib.sha256(
            json.dumps(tuple_report, sort_keys=True, ensure_ascii=False).encode("utf-8"),
        ).hexdigest()
        print(json.dumps(tuple_report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except Exception as error:  # noqa: BLE001 - explicit error projection
        print(json.dumps({
            "schema": "harness-version-tuple/1",
            "error": str(error),
        }))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
