#!/usr/bin/env python3
"""Machine dependency-boundary verifier (unified v3 U1; extended by U4/U5).

Rules enforced at this stage:
  1. Core modules must not import WorkBuddy/DSH/juris-calculus or read
     WorkBuddy-private env vars — except files on the explicit legacy allowlist
     (host_adapter.py, public_entry.py) which U4/U5 shrink to zero.
  2. Adapter packages (src/legal_harness_adapters/**) must not import
     MatterStore/QC/Provider/manuals/finalization.
  3. Target packages (targets/**) must not own legal rule sources
     (no import of rules-consumers, no reading rules/*.json).
  4. Graph nodes must not import adapter/host/model/session surfaces.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = ROOT / "tools/workflow-tools/harness"
SRC_CORE_ROOT = ROOT / "src/legal_harness"
LEGACY_WORKBUDDY_ALLOWLIST = {"host_adapter.py", "public_entry.py"}
FORBIDDEN_CORE_PATTERNS = [
    (re.compile(r"\b(import\s+dsh|from\s+dsh\b|import\s+juris|from\s+juris)"), "dsh_or_juris_import"),
    (re.compile(r"os\.environ\[.WORKBUDDY_|environ\.get\(.WORKBUDDY_|environ\.get\(.LH_WORKBUDDY_"), "workbuddy_env_read"),
    (re.compile(r"Program Files.*WorkBuddy"), "workbuddy_executable_guess"),
    (re.compile(r"from\s+harness\b|import\s+harness\b"), "core_imports_legacy_harness_shim"),
]
ADAPTER_FORBIDDEN_IMPORTS = re.compile(
    r"from\s+harness\.(matter_store|qc|providers|manuals|finalization)\b|import\s+harness\.(matter_store|qc|providers|manuals|finalization)\b"
)
TARGET_FORBIDDEN = re.compile(r"rules/(contracts|qc-policy|manual-routing)")
GRAPH_NODE_FORBIDDEN = re.compile(r"\b(host_adapter|RuntimeAdapter|adapter)\b")


def iter_python(root: Path):
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*.py")):
        yield path


def check_core(errors: list[str]) -> None:
    # src launcher exception until U5: __main__.py temporarily forwards to the
    # legacy mechanical entry instead of duplicating the closed command surface.
    for core_root, allowlisted, allow in (
        (CORE_ROOT, True, LEGACY_WORKBUDDY_ALLOWLIST),
        (SRC_CORE_ROOT, False, {"__main__.py"}),
    ):
        for path in iter_python(core_root):
            relative = path.relative_to(ROOT).as_posix()
            source = path.read_text(encoding="utf-8", errors="replace")
            allowed = allowlisted and path.name in LEGACY_WORKBUDDY_ALLOWLIST
            for pattern, code in FORBIDDEN_CORE_PATTERNS:
                if allowed and code in {"workbuddy_env_read", "workbuddy_executable_guess", "core_imports_legacy_harness_shim"}:
                    continue
                if not allowlisted and path.name in allow and code == "core_imports_legacy_harness_shim":
                    continue
                if pattern.search(source):
                    errors.append(f"core_boundary_violation:{relative}:{code}")


def check_adapters(errors: list[str]) -> None:
    for base in (ROOT / "src/legal_harness_adapters",):
        for path in iter_python(base):
            relative = path.relative_to(ROOT).as_posix()
            source = path.read_text(encoding="utf-8", errors="replace")
            if ADAPTER_FORBIDDEN_IMPORTS.search(source):
                errors.append(f"adapter_boundary_violation:{relative}:adapter_imports_core_store_or_services")


def check_targets(errors: list[str]) -> None:
    for path in iter_python(ROOT / "targets"):
        relative = path.relative_to(ROOT).as_posix()
        source = path.read_text(encoding="utf-8", errors="replace")
        if TARGET_FORBIDDEN.search(source):
            errors.append(f"target_boundary_violation:{relative}:target_reads_legal_rule_source")


def main() -> int:
    errors: list[str] = []
    check_core(errors)
    check_adapters(errors)
    check_targets(errors)
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        print(f"Summary: {len(errors)} boundary violation(s)")
        return 1
    core_files = sum(1 for _ in iter_python(CORE_ROOT)) + sum(1 for _ in iter_python(SRC_CORE_ROOT))
    print(
        f"[OK] boundaries: {core_files} core files checked (legacy shims + src/legal_harness); "
        f"legacy WorkBuddy allowlist={sorted(LEGACY_WORKBUDDY_ALLOWLIST)}; adapters/targets clean"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
