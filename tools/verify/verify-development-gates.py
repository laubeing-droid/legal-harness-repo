#!/usr/bin/env python3
"""Verify gate wiring, dependencies, hook/CI and fail-safe path routing."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
errors: list[str] = []


def require(condition: bool, message: str) -> None:
    if not condition:
        errors.append(message)


def document_contract_errors(root: Path) -> list[str]:
    found: list[str] = []
    manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    manual_path = root / "docs/USER-MANUAL.md"
    manual = manual_path.read_text(encoding="utf-8")
    system_readme = (root / "skills/system/README.md").read_text(encoding="utf-8")
    if manifest.get("commands") != ["legal-harness"]:
        found.append("public_command_manifest_drift")
    if len(manifest.get("agents", [])) != 5 or manifest.get("skills"):
        found.append("public_surface_count_drift")
    for marker in (
        f"> 版本：{manifest.get('version')}",
        "1 Command / 5 Agents / 0 Skills",
        "/legal-harness:legal-harness",
    ):
        if marker not in manual:
            found.append(f"user_manual_marker_missing:{marker}")
    if "loopguard" in manual or "loopguard" in system_readme:
        found.append("retired_loopguard_documented")
    link_pattern = re.compile(r"!?\[[^]]*\]\(([^)]+)\)")
    for path in sorted(root.rglob("*.md")):
        if ".git" in path.parts:
            continue
        for raw_target in link_pattern.findall(path.read_text(encoding="utf-8")):
            target = raw_target.strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            target = target.split("#", 1)[0]
            if not target or "://" in target or target.startswith(("#", "mailto:", "/")):
                continue
            if not (path.parent / target).resolve().exists():
                found.append(f"broken_markdown_link:{path.relative_to(root)}:{target}")
    return found


requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
declared = {line.split(">=", 1)[0].strip(): line.split(">=", 1)[1].strip() for line in requirements if ">=" in line and not line.lstrip().startswith("#")}
require(declared == {"python-docx": "1.2,<2", "lxml": "6.0,<7", "cryptography": "50.0,<51", "tzdata": "2026.3,<2027"}, "direct_dependencies_drift")
for package in declared:
    try:
        importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        errors.append(f"missing_dependency:{package}")

verify_text = (ROOT / "verify.ps1").read_text(encoding="utf-8")
affected_path = ROOT / "tools/verify/affected_checks.py"
affected_text = affected_path.read_text(encoding="utf-8")
for path in sorted((ROOT / "tests").glob("test_*.py")):
    require(f"tests.{path.stem}" in verify_text, f"test_outside_full_gate:{path.name}")
for path in sorted((ROOT / "tools/verify").glob("verify-*.py")):
    windows = f"tools\\verify\\{path.name}"
    slash = f"tools/verify/{path.name}"
    require(windows in verify_text, f"verifier_outside_full_gate:{path.name}")
    require(slash in affected_text, f"verifier_outside_targeted_gate:{path.name}")

hook = (ROOT / ".githooks/pre-commit").read_text(encoding="utf-8")
prepush = (ROOT / ".githooks/pre-push").read_text(encoding="utf-8")
workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
require("verify.ps1" in hook and "powershell.exe" in hook, "precommit_not_full_gate")
require(
    all(marker in prepush for marker in ("verify.ps1", "-Full", "verify-publication-sanitization.py", "verify-s7-release.py")),
    "prepush_release_gates_incomplete",
)
require("push:" in workflow and "pull_request:" in workflow and ".\\verify.ps1" in workflow, "ci_gate_incomplete")
require("offline-full:" in workflow and "supply-chain:" in workflow, "ci_required_jobs_missing")
require("[switch]$Targeted" in verify_text and "affected_checks.py" in verify_text, "targeted_entry_missing")
require("[switch]$CheckEnv" in verify_text and "doctor.py" in verify_text, "doctor_entry_missing")
require(
    verify_text.count("doctor.py") >= 2
    and verify_text.index("Write-Host '[RUN] tools") < verify_text.index("$RequiredPaths"),
    "full_doctor_gate_missing",
)
errors.extend(document_contract_errors(ROOT))

spec = importlib.util.spec_from_file_location("affected", affected_path)
assert spec and spec.loader
affected = importlib.util.module_from_spec(spec)
spec.loader.exec_module(affected)
require(affected.plan_for_paths(["rules/manual-routing.yaml"]) == {"full": False, "groups": ["manuals"]}, "manual_route_incorrect")
require(affected.plan_for_paths(["tools/workflow-tools/harness/matter_store.py"]) == {"full": False, "groups": ["harness"]}, "harness_route_incorrect")
require(affected.plan_for_paths(["tools/workflow-tools/harness/providers.py"]) == {"full": False, "groups": ["harness", "knowledge"]}, "provider_route_incorrect")
require(affected.plan_for_paths(["tools/workflow-tools/harness/finalization.py"]) == {"full": False, "groups": ["harness", "templates"]}, "finalization_route_incorrect")
require(affected.plan_for_paths(["rules/runtime-environment.json"]) == {"full": False, "groups": ["development", "harness"]}, "runtime_environment_route_incorrect")
require(affected.plan_for_paths(["rules/contracts/acceptance-evidence.schema.json"]) == {"full": False, "groups": ["acceptance", "harness"]}, "acceptance_contract_route_incorrect")
require(affected.plan_for_paths(["rules/contracts/incident-state-receipt.schema.json"]) == {"full": False, "groups": ["acceptance", "harness"]}, "incident_contract_route_incorrect")
require(affected.plan_for_paths(["rules/production-gates.yaml"]) == {"full": False, "groups": ["acceptance", "release"]}, "production_gate_route_incorrect")
require(affected.plan_for_paths(["unknown-surface.txt"])["full"] is True, "unknown_path_not_fail_safe")

configured = subprocess.run(["git", "-C", str(ROOT), "config", "--local", "--get", "core.hooksPath"], capture_output=True, text=True, check=False).stdout.strip()
require(configured == ".githooks", "hooksPath_not_configured")
hook_modes = subprocess.run(
    ["git", "-C", str(ROOT), "ls-files", "-s", ".githooks/pre-commit", ".githooks/pre-push"],
    capture_output=True, text=True, check=False,
).stdout.splitlines()
require(len(hook_modes) == 2 and all(line.startswith("100755 ") for line in hook_modes), "tracked_hooks_not_executable")

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] development gates: all tests/verifiers wired; hook, CI and routes closed")
