from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/acceptance"))

from isolation_runner import GATE_IDS, IsolationError, run_probe  # noqa: E402


class S8IsolationTests(unittest.TestCase):
    def test_closed_probe_is_complete_and_default_profile_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); default = root / "default/.workbuddy"; default.mkdir(parents=True)
            (default / "marker.json").write_text('{"unchanged":true}\n', encoding="utf-8")
            host_probe = root / "host-probe.json"
            host_probe.write_text(json.dumps({"host_status": "CLOSED_BLOCK", "live": False}), encoding="utf-8")
            receipt = run_probe(default, root / "isolated", host_probe, "a" * 64)
            self.assertEqual(receipt["status"], "CLOSED_BLOCK")
            self.assertTrue(receipt["default_profile_unchanged"])
            self.assertTrue(receipt["default_profile_hash_complete"])
            self.assertEqual(len(receipt["gate_reports"]), len(GATE_IDS))
            self.assertEqual(len(receipt["coverage"]["modes"]), 4)
            self.assertEqual(len(receipt["coverage"]["outputs"]), 4)
            self.assertEqual(len(receipt["coverage"]["roles"]), 5)
            self.assertNotIn("general-purpose", json.dumps(receipt))
            for report in receipt["gate_reports"]:
                value = json.loads(Path(report["path"]).read_bytes())
                self.assertEqual(value["status"], "CLOSED_BLOCK")
                self.assertFalse(value["skip_allowed"])

    def test_default_and_isolated_roots_must_be_disjoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); probe = root / "probe.json"; probe.write_text('{"host_status":"CLOSED_BLOCK","live":false}', encoding="utf-8")
            with self.assertRaisesRegex(IsolationError, "disjoint"):
                run_probe(root, root / "child", probe, "b" * 64)


if __name__ == "__main__":
    unittest.main()
