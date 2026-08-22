from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.matter_store import MatterStore  # noqa: E402


store = MatterStore(Path(sys.argv[1]))
connection: sqlite3.Connection = store._connect()  # noqa: SLF001 - crash-recovery fixture
connection.execute("BEGIN IMMEDIATE")
connection.execute("UPDATE runs SET status='PAUSED' WHERE run_id=?", (sys.argv[2],))
os._exit(73)
