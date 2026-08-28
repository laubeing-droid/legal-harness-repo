#!/usr/bin/env python3
"""Fail-safe affected-path routing for the current production surface."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PYTHON = sys.executable
VALIDATORS = {
    "development": "tools/verify/verify-development-gates.py",
    "publication": "tools/verify/verify-publication-sanitization.py",
    "environment": "tools/verify/verify-runtime-environment.py",
    "harness": "tools/verify/verify-harness.py",
    "agents": "tools/verify/verify-agent-frontmatter.py",
    "connectors": "tools/verify/verify-connectors.py",
    "benchmark": "tools/verify/verify-benchmark-scenarios.py",
    "s0": "tools/verify/verify-s0-fact-freeze.py",
    "s1": "tools/verify/verify-s1-contracts.py",
    "s2": "tools/verify/verify-s2-state-core.py",
    "s3": "tools/verify/verify-s3-host-boundary.py",
    "s4": "tools/verify/verify-s4-providers.py",
    "s5": "tools/verify/verify-s5-manuals-observer.py",
    "s6": "tools/verify/verify-s6-qc-finalization.py",
    "s7": "tools/verify/verify-s7-release.py",
    "s8": "tools/verify/verify-s8-isolation.py",
    "s9": "tools/verify/verify-s9-acceptance.py",
    "s10": "tools/verify/verify-s10-activation.py",
    "traceability": "tools/verify/verify-skill-asset-traceability.py",
    "boundaries": "tools/verify/verify-boundaries.py",
    "external": "tools/verify/verify-external-contracts.py",
    "replay": "tools/replay/replay_all.py",
    "behavior_benchmark": "tools/benchmark/behavior_ab.py",
}
GROUPS = {
    "harness": {
        "validators": {"harness", "agents", "connectors", "s1", "s2", "s3", "s4", "s5", "s6", "boundaries", "external", "replay", "behavior_benchmark"},
        "tests": {"tests.test_s1_contracts", "tests.test_s2_matter_store", "tests.test_s2_public_entry", "tests.test_s3_host_adapter", "tests.test_s4_providers", "tests.test_s5_manuals_observer", "tests.test_s6_qc_finalization", "tests.test_workbuddy_yaml", "tests.test_u1_contracts", "tests.test_u2_runtime", "tests.conformance.test_runtime_adapter_conformance", "tests.test_u4_workbuddy_adapter", "tests.test_u6_sanitization", "tests.test_u7_behavior", "tests.test_u8_reuse", "tests.test_u9_projection", "tests.test_u10_external_privacy"},
    },
    "manuals": {"validators": {"s1", "s5", "traceability"}, "tests": {"tests.test_s1_contracts", "tests.test_s5_manuals_observer"}},
    "knowledge": {"validators": {"s4"}, "tests": {"tests.test_s4_providers"}},
    "templates": {"validators": {"s6"}, "tests": {"tests.test_word_template", "tests.test_s6_qc_finalization"}},
    "benchmark": {"validators": {"benchmark"}, "tests": {"tests.test_benchmark_scenarios"}},
    "inventory": {"validators": {"s0"}, "tests": set()},
    "development": {"validators": {"development", "publication", "environment"}, "tests": {"tests.test_publication_sanitization", "tests.test_runtime_environment"}},
    "release": {"validators": {"harness", "connectors", "s5", "s7"}, "tests": {"tests.test_s7_release"}},
    "acceptance": {"validators": {"s8", "s9", "s10"}, "tests": {"tests.test_s8_isolation", "tests.test_s9_acceptance", "tests.test_s10_activation"}},
}


def normalize(path: str) -> str:
    value = path.replace("\\", "/").lower()
    return value[2:] if value.startswith("./") else value


def group_for_path(path: str) -> list[str]:
    path = normalize(path)
    if path.startswith(("tools/verify/", "tests/")) or path == "verify.ps1":
        return []
    if path.startswith("tools/inventory/") or path.startswith("docs/upgrades/20260822-s0-current-"):
        return ["inventory"]
    if path.startswith(("manuals/", "tools/manuals/", "tools/observer/")) or path == "rules/manual-routing.yaml":
        return ["manuals"]
    if path in {
        "rules/contracts/acceptance-evidence.schema.json",
        "rules/contracts/activation-command.schema.json",
        "rules/contracts/activation-state-receipt.schema.json",
        "rules/contracts/incident-signal.schema.json",
        "rules/contracts/incident-state-receipt.schema.json",
        "rules/contracts/production-gate-report.schema.json",
    }:
        return ["harness", "acceptance"]
    if path == "rules/runtime-environment.json":
        return ["harness", "development"]
    if path.startswith("tools/workflow-tools/harness/providers.py"):
        return ["harness", "knowledge"]
    if path.startswith(("rules/document-types.json", "rules/qc-policy.json", "tools/workflow-tools/harness/word_template.py", "tools/workflow-tools/harness/finalization.py", "tools/workflow-tools/harness/qc.py")):
        return ["harness", "templates"]
    if path.startswith(("tools/contracts/", "rules/contracts/", "rules/generated/", "rules/role-contracts/", "agents/", "commands/", "skills/legal-harness/", "tools/workflow-tools/harness/")) or path == "rules/runtime-environment.json":
        return ["harness"]
    if path.startswith(("tools/benchmark/", "tools/workflow-tools/benchmark/", "tests/fixtures/benchmark-scenarios/")) or path == "benchmark-scenarios.jsonl":
        return ["benchmark"]
    if path == "rules/production-gates.yaml":
        return ["release", "acceptance"]
    if path.startswith(("tools/release/", ".codebuddy-plugin/")) or path in {"plugin.json", "install.ps1", "uninstall.ps1", "notice", "requirements.lock", "rules/package-allowlist.json", "rules/production-gates.yaml", "rules/windows-broker-service.json"}:
        return ["release"]
    if path.startswith(("tools/acceptance/", "tools/activation/")) or path in {"rules/acceptance-inputs.json", "rules/current-readiness.json", "rules/requirement-closure.json"}:
        return ["acceptance"]
    if path.startswith(("docs/", ".github/", ".githooks/")) or path in {"agents.md", "readme.md", "requirements.txt", ".gitignore"}:
        return ["development"]
    return []


def plan_for_paths(paths: list[str]) -> dict[str, object]:
    groups: set[str] = set()
    for path in paths:
        matched = group_for_path(path)
        if not matched:
            return {"full": True, "groups": []}
        groups.update(matched)
    return {"full": not groups, "groups": sorted(groups)}


def changed_paths() -> list[str]:
    paths: set[str] = set()
    for command in (["git", "diff", "--name-only", "HEAD"], ["git", "diff", "--cached", "--name-only"], ["git", "ls-files", "--others", "--exclude-standard"]):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        if result.returncode:
            return []
        paths.update(line for line in result.stdout.splitlines() if line)
    return sorted(paths)


def run_targeted(paths: list[str]) -> int:
    plan = plan_for_paths(paths)
    if plan["full"]:
        print("[INFO] validation-system-wide or unknown change; falling back to Full")
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "verify.ps1"), "-Full"], cwd=ROOT, check=False).returncode
    validators = {"development", "publication", "environment"}
    tests: set[str] = set()
    for group in plan["groups"]:
        validators.update(GROUPS[group]["validators"])
        tests.update(GROUPS[group]["tests"])
    failures = 0
    with tempfile.TemporaryDirectory(prefix="lh-targeted-") as temporary:
        env = os.environ.copy()
        env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "TEMP": temporary, "TMP": temporary, "LH_LEGAL_STATE_ROOT": str(Path(temporary) / "state")})
        for name, path in VALIDATORS.items():
            if name in validators:
                failures += subprocess.run([PYTHON, "-B", path], cwd=ROOT, env=env, check=False).returncode != 0
        if tests:
            failures += subprocess.run([PYTHON, "-B", "-m", "unittest", *sorted(tests), "-v"], cwd=ROOT, env=env, check=False).returncode != 0
    print(f"[SUMMARY] targeted blocking failures: {failures}")
    return 0 if failures == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", action="append", default=[])
    args = parser.parse_args()
    return run_targeted(args.path or changed_paths())


if __name__ == "__main__":
    raise SystemExit(main())
