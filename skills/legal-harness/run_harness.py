#!/usr/bin/env python3
"""从真实插件根定位 Harness，避免把技能子目录误当插件根。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


class RuntimePathError(RuntimeError):
    pass


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def _explicit_directory(raw: str, label: str, *, must_exist: bool) -> Path:
    candidate = Path(raw)
    if not candidate.is_absolute():
        raise RuntimePathError(f"{label}_must_be_absolute")
    if _has_link_component(candidate):
        raise RuntimePathError(f"{label}_symlink_forbidden")
    if must_exist and not candidate.is_dir():
        raise RuntimePathError(f"{label}_must_be_directory")
    if candidate.exists() and not candidate.is_dir():
        raise RuntimePathError(f"{label}_must_be_directory")
    return candidate.resolve(strict=must_exist)


def _overlap(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def plugin_root() -> Path:
    configured = os.environ.get("WORKBUDDY_PLUGIN_ROOT")
    root = (
        _explicit_directory(configured, "plugin_root", must_exist=True)
        if configured is not None
        else Path(__file__).resolve().parents[2]
    )
    configured_state = os.environ.get("LH_LEGAL_STATE_ROOT")
    if configured_state is not None:
        state_root = _explicit_directory(
            configured_state, "state_root", must_exist=False,
        )
        if _overlap(root, state_root):
            raise RuntimePathError("plugin_and_state_roots_must_be_physically_separate")
    return root


def main() -> int:
    try:
        entry = plugin_root() / "tools/workflow-tools/harness/public_entry.py"
    except RuntimePathError as error:
        print(f"[FAIL] harness_not_started:{error}")
        return 1
    if not entry.is_file():
        print("[FAIL] harness_not_started")
        return 1
    completed = subprocess.run([sys.executable, str(entry), *sys.argv[1:]], check=False)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
