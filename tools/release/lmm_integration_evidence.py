#!/usr/bin/env python3
"""ROOT07 integration evidence producer.

Runs the custody → CAS revision → DOCX finalization → delivery-receipt chain
against the pinned legal-math-modeling subject and writes the integration
evidence JSON (both commits, math run id, contract fingerprints, per-stage
results). Requires a real math checkout at the pinned commit — via
LH_MATH_MODELING_ROOT, or it clones the public repository into the cache
directory and pins it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.lmm.lmm_e2e import (  # noqa: E402
    run_integration_chain,
    write_integration_evidence,
)
from legal_harness.integrations.lmm.lmm_source import (  # noqa: E402
    ENV_ROOT,
    PINNED_COMMIT,
    MathSubjectError,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-root",
        default=str(ROOT / "work" / "harness-integration" / "state"),
        help="custody state root (default: work/harness-integration/state)",
    )
    parser.add_argument(
        "--cache-root",
        default=str(ROOT / "work" / "lmm-cache"),
        help="clone cache for the pinned math repository when "
        f"{ENV_ROOT} is not set",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "work" / "harness-integration" / "integration-evidence.json"),
    )
    args = parser.parse_args()

    state_root = Path(args.state_root)
    state_root.mkdir(parents=True, exist_ok=True)
    docx_target = state_root / "root07-delivery.docx"
    try:
        payload = run_integration_chain(
            state_root, docx_target, math_cache_root=Path(args.cache_root)
        )
    except MathSubjectError as error:
        print(f"[FAIL] pinned math subject unavailable: {error}")
        return 1
    target = write_integration_evidence(payload, Path(args.output))
    content = target.read_text(encoding="utf-8")
    if PINNED_COMMIT not in content:
        print("[FAIL] evidence missing pinned math commit")
        return 1
    print(f"[OK] integration evidence written: {target}")
    print(f"     math commit: {payload['math']['math_identity']['commit']}")
    print(f"     harness commit: {payload['harness']['commit']}")
    for name, stage in sorted(payload["stages"].items()):
        print(f"     stage {name}: recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
