"""Path-safety helpers shared by Core and the WorkBuddy adapter.

SPLIT-LOCAL-3: no protected-key loader — the local runtime uses no
self-built keys. Integrity is by content hash and binding, not by secret.
"""

from __future__ import annotations

from pathlib import Path


def has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent
