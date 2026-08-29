"""Legal Harness 运行包。"""

# LHRP-1 compatibility bootstrap: stable Core code lives in src/ while the
# legacy import path remains a no-fallback thin shim until a future protocol
# major-version cutover. This shim inserts src/ for legacy consumers only.
import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[3] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
