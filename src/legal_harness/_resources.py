"""Rules-data resolution for dev checkout vs installed wheel (M2 fix).

Dev checkout: the repo ``rules/`` tree is authoritative (live-editable,
verifier-synced). Installed wheel: the packaged snapshot under
``legal_harness/data/rules`` (copied at build time, drift-guarded by
tests/test_jusbench_business_contracts.py::PackageRulesSyncTests). Every
module resolves rules files through this module instead of reconstructing
the repository root from ``__file__`` parents — under site-packages those
parents point into the venv, where no ``rules/`` exists.
"""

from __future__ import annotations

from pathlib import Path

_PACKAGE_ROOT = Path(__file__).resolve().parent / "data"
_DEV_ROOT = Path(__file__).resolve().parents[2]


def _dev_rules() -> Path:
    return _DEV_ROOT / "rules"


def _packaged_rules() -> Path:
    return _PACKAGE_ROOT / "rules"


def base_root() -> Path:
    """Root that holds ``rules/`` for this interpreter: repo root in a dev
    checkout, the packaged data root inside an installed wheel."""
    if _dev_rules().is_dir():
        return _DEV_ROOT
    return _PACKAGE_ROOT


def rules_file(rel: str) -> Path:
    dev = _dev_rules() / rel
    if dev.is_file():
        return dev
    return _packaged_rules() / rel


def rules_dir(rel: str) -> Path:
    dev = _dev_rules() / rel
    if dev.is_dir():
        return dev
    return _packaged_rules() / rel
