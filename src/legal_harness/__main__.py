"""Generic Legal Harness CLI: python -m legal_harness (unified v3 U2).

Runtime-neutral entry over the same closed command surface as the WorkBuddy
mechanical entry. Temporary bootstrap: harness modules still live under
tools/workflow-tools until the U5 physical move; this launcher wires the repo
paths explicitly and never defaults WorkBuddy host configuration.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _path in (
    str(_REPO_ROOT / "src"),
    str(_REPO_ROOT / "tools/workflow-tools"),
):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from harness.public_entry import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
