#!/usr/bin/env python3
"""P5 baseline-only 契约判定：开源派生包的共享门禁豁免入口。

派生包以 profile/persona-mode.yaml 的 persona_mode: baseline_only 为标记；
主仓库缺省 full，所有校验保持全量语义。verifier 只在确认 baseline_only 时
收窄与个人面（persona/来源材料/场景包/归档卷）相关的断言，其余断言不变。
"""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.workbuddy_yaml import safe_load_path  # noqa: E402


def repo_root(caller_file: str | Path) -> Path:
    return Path(caller_file).resolve().parents[2]


def is_baseline_only(root: Path) -> bool:
    path = root / "profile/persona-mode.yaml"
    if not path.is_file():
        return False
    try:
        value = safe_load_path(path)
    except Exception:
        return False
    return isinstance(value, dict) and value.get("persona_mode") == "baseline_only"
