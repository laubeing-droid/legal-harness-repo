"""Legal Harness 运行包。"""

# Temporary bootstrap (unified v3 U2–U5): the Core LHRP package lives in src/
# while the legacy harness modules remain under tools/workflow-tools until the
# U5 physical move. This shim inserts src/ so `import legal_harness` works for
# every consumer of this package. Removed in U5.
import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[3] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
