"""Protected key reading for Core governance surfaces (unified v3 U5).

Keys live only inside `<state_root>/credentials` as absolute, link-free
regular files. The WorkBuddy adapter keeps its own host-flavoured key loader;
this module is the Core-owned equivalent for activation/incident keys.
"""

from __future__ import annotations

import os
from pathlib import Path


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def default_state_root() -> Path:
    configured = os.environ.get("LH_LEGAL_STATE_ROOT")
    if configured:
        candidate = Path(configured)
        if not candidate.is_absolute() or _has_link_component(candidate):
            raise RuntimeError("lh_legal_state_root_not_absolute_regular_path")
        return candidate.resolve()
    return (Path.home() / ".workbuddy/state/legal-harness").resolve()


def read_protected_key(environment_name: str, state_root: Path | None = None) -> bytes:
    path_value = os.environ.get(environment_name)
    if not path_value:
        raise RuntimeError(f"{environment_name.lower()}_missing")
    candidate = Path(path_value)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise RuntimeError(f"{environment_name.lower()}_not_absolute_protected_file")
    root = (state_root or default_state_root()).resolve()
    path = candidate.resolve()
    if path.parent != (root / "credentials").resolve() or not path.is_file() or path.is_symlink():
        raise RuntimeError(f"{environment_name.lower()}_outside_protected_credentials")
    try:
        content = path.read_bytes()
    except OSError as error:
        raise RuntimeError(f"{environment_name.lower()}_unreadable") from error
    if len(content) < 32:
        raise RuntimeError(f"{environment_name.lower()}_invalid")
    return content
