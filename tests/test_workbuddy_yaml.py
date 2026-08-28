#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WorkBuddy 有限 YAML 解析器的数字类型和嵌套列表回归。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness import workbuddy_yaml as YAML  # noqa: E402


class WorkBuddyYAMLTest(unittest.TestCase):
    """验证显式字符串不被数字化，未加引号的有限小数保持float。"""

    def test_runtime_module_is_the_only_yaml_reader_source(self) -> None:
        self.assertEqual(
            Path(YAML.__file__).resolve(),
            (ROOT / "src/legal_harness/workbuddy_yaml.py").resolve(),
        )
        legacy = (ROOT / "tools/workflow-tools/harness/workbuddy_yaml.py").read_text(encoding="utf-8")
        self.assertIn("sys.modules[__name__] = _impl", legacy)
        self.assertFalse((ROOT / "tools/verify/workbuddy_yaml.py").exists())

    def test_quoted_version_and_unquoted_decimal_scientific_types(self) -> None:
        """schema版本字符串与四种要求的小数/科学计数必须严格分型。"""

        value = YAML.safe_load(
            'schema_version: "1.0"\n'
            "half: 0.5\nscore: 40.79\nnegative: -0.25\nscientific: 1e-3\n"
        )
        self.assertEqual(value, {
            "schema_version": "1.0", "half": 0.5, "score": 40.79,
            "negative": -0.25, "scientific": 1e-3,
        })
        self.assertIsInstance(value["schema_version"], str)
        self.assertTrue(all(isinstance(value[key], float) for key in (
            "half", "score", "negative", "scientific",
        )))
        with self.assertRaisesRegex(YAML.YAMLError, "non-finite decimal scalar"):
            YAML.safe_load("overflow: 1e999\n")

    def test_nested_block_lists_preserve_scalar_and_mapping_values(self) -> None:
        """父键下块列表及复杂列表项须按缩进恢复完整嵌套语义。"""

        value = YAML.safe_load(
            "fields:\n  - facts\n  - claims\n"
            "rows:\n  -\n    score: -0.25\n    enabled: true\n"
        )
        self.assertEqual(value, {
            "fields": ["facts", "claims"],
            "rows": [{"score": -0.25, "enabled": True}],
        })

    def test_duplicate_keys_and_unterminated_quotes_fail_closed(self) -> None:
        with self.assertRaisesRegex(YAML.YAMLError, "duplicate mapping key"):
            YAML.safe_load("same: first\nsame: second\n")
        with self.assertRaisesRegex(YAML.YAMLError, "duplicate mapping key"):
            YAML.safe_load("rows:\n  - same: first\n    same: second\n")
        with self.assertRaisesRegex(YAML.YAMLError, "single-quoted"):
            YAML.safe_load("value: 'unterminated\n")
        with self.assertRaisesRegex(YAML.YAMLError, "double-quoted"):
            YAML.safe_load('value: "unterminated\n')


if __name__ == "__main__":
    unittest.main()
