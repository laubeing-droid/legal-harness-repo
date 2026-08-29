"""WorkBuddy Target composition (unified v3 U4).

The only place WorkBuddy environment variables are resolved. New
LH_WORKBUDDY_* variables win over legacy aliases; when both are set and
disagree the target fails closed. The Target owns no legal rules: it composes
the Core ApplicationService with the WorkBuddy adapter.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_TARGET_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _TARGET_ROOT.parent
for _path in (str(_REPO_ROOT / "src"), str(_REPO_ROOT / "tools/workflow-tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from harness.application_service import ApplicationService  # noqa: E402
from legal_harness_adapters.workbuddy_v1 import (  # noqa: E402
    HostAdapterUnavailable,
    WorkBuddyHostAdapter,
    load_protected_key,
)

PRODUCTION_GATES_PATH = _REPO_ROOT / "rules/production-gates.yaml"


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


_WORKBUDDY_ENV_PAIRS = {
    ("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT"),
    ("LH_WORKBUDDY_BROKER_VERIFY_KEY", "LH_HOST_BROKER_VERIFY_KEY"),
}


def resolve_env(new_name: str, legacy_name: str) -> str | None:
    """New variable wins; legacy-only still reads; disagreement fails closed.

    Environment reads are literal per supported pair so the runtime-environment
    contract stays statically verifiable.
    """
    if (new_name, legacy_name) not in _WORKBUDDY_ENV_PAIRS:
        raise ValueError(f"workbuddy_env_pair_unknown:{new_name}:{legacy_name}")
    if new_name == "LH_WORKBUDDY_PLUGIN_ROOT":
        new_value = os.environ.get("LH_WORKBUDDY_PLUGIN_ROOT")
        legacy_value = os.environ.get("WORKBUDDY_PLUGIN_ROOT")
    else:
        new_value = os.environ.get("LH_WORKBUDDY_BROKER_VERIFY_KEY")
        legacy_value = os.environ.get("LH_HOST_BROKER_VERIFY_KEY")
    if new_value is not None and legacy_value is not None and new_value != legacy_value:
        raise ValueError(f"workbuddy_env_conflict:{new_name}:{legacy_name}")
    return new_value if new_value is not None else legacy_value


def _safe_absolute(value: str, code: str) -> Path:
    candidate = Path(value)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise ValueError(code)
    return candidate.resolve()


def workbuddy_plugin_root(repo_root: Path) -> Path:
    value = resolve_env("LH_WORKBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT")
    if value is None:
        return repo_root.resolve()
    resolved = _safe_absolute(value, "workbuddy_plugin_root_not_absolute_regular_directory")
    if not resolved.is_dir() or resolved.is_symlink():
        raise ValueError("workbuddy_plugin_root_not_absolute_regular_directory")
    return resolved


def broker_verification_key(state_root: Path) -> bytes:
    value = resolve_env("LH_WORKBUDDY_BROKER_VERIFY_KEY", "LH_HOST_BROKER_VERIFY_KEY")
    if value is None:
        return load_protected_key("LH_HOST_BROKER_VERIFY_KEY")
    candidate = _safe_absolute(value, "workbuddy_broker_verify_key_not_absolute_protected_file")
    if candidate.parent != (state_root / "credentials").resolve() or not candidate.is_file() or candidate.is_symlink():
        raise ValueError("workbuddy_broker_verify_key_outside_protected_credentials")
    content = candidate.read_bytes()
    if len(content) < 32:
        raise ValueError("workbuddy_broker_verify_key_invalid")
    return content


def state_root() -> Path:
    configured = os.environ.get("LH_LEGAL_STATE_ROOT")
    if configured:
        resolved = _safe_absolute(configured, "lh_legal_state_root_not_absolute_regular_path")
    else:
        resolved = (Path.home() / ".workbuddy/state/legal-harness").resolve()
    plugin_root = workbuddy_plugin_root(_REPO_ROOT)
    if resolved == plugin_root or resolved in plugin_root.parents or plugin_root in resolved.parents:
        raise ValueError("legal_state_root_not_physically_separated")
    return resolved


def material_root() -> Path | None:
    configured = os.environ.get("LH_LEGAL_MATERIAL_ROOT")
    if not configured:
        return None
    return _safe_absolute(configured, "lh_legal_material_root_not_absolute_regular_directory")


def local_knowledge_provider() -> Any | None:
    configured_root = os.environ.get("LH_KNOWLEDGE_PROVIDER_ROOT")
    configured_key = os.environ.get("LH_KNOWLEDGE_PROVIDER_VERIFY_KEY")
    if not configured_root and not configured_key:
        return None
    if not configured_root or not configured_key:
        return None
    from harness.providers import LocalSignedSnapshotProvider

    root = _safe_absolute(configured_root, "lh_knowledge_provider_paths_not_absolute_regular")
    key = _safe_absolute(configured_key, "lh_knowledge_provider_paths_not_absolute_regular")
    return LocalSignedSnapshotProvider(root, key)


def sanitized_roots() -> tuple[Path, Path]:
    """Explicit sanitization roots (never plugin/state/raw-material roots)."""
    from legal_harness.sanitization.trust import safe_root

    return safe_root("LH_SANITIZATION_TRUST_ROOT"), safe_root("LH_SANITIZED_BUNDLE_ROOT")


def build_application() -> ApplicationService:
    """Compose the Core application with the WorkBuddy adapter and resolved config."""
    root = state_root()
    # The broker key may legitimately be absent on an unqualified host; the
    # adapter and the probe path fail closed later, at use time.
    try:
        broker_key = broker_verification_key(root)
    except HostAdapterUnavailable:
        broker_key = None
    adapter = WorkBuddyHostAdapter(
        root,
        verification_key=broker_key,
        plugin_root=workbuddy_plugin_root(_REPO_ROOT),
    )
    knowledge_provider = local_knowledge_provider()
    application = ApplicationService(
        root,
        host_adapter=adapter,
        material_root=material_root(),
        knowledge_provider=knowledge_provider,
        holiday_calendar=knowledge_provider,
        broker_verification_key=broker_key,
    )
    return application
