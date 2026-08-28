#!/usr/bin/env python3
"""Build the point-in-time S0 inventory, host probe and traceability matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


ALLOWED_ACTIONS = {"keep", "rewrite", "migrate", "archive", "delete", "investigate"}
REQUIRED_HOST_EVENTS = {
    "PreToolUse",
    "SubagentStart",
    "SubagentStop",
    "PostToolUse",
    "SessionStart",
    "SessionEnd",
}


def run(root: Path, *args: str) -> bytes:
    return subprocess.check_output(args, cwd=root)


def git_paths(root: Path, *args: str) -> list[str]:
    raw = run(root, "git", "-c", "core.quotepath=false", *args, "-z")
    return [part.decode("utf-8") for part in raw.split(b"\0") if part]


def git_index(root: Path) -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    for record in run(
        root, "git", "-c", "core.quotepath=false", "ls-files", "--stage", "-z"
    ).split(b"\0"):
        if not record:
            continue
        metadata, path = record.decode("utf-8").split("\t", 1)
        mode, object_id, stage = metadata.split()
        if stage != "0" or path in entries:
            raise ValueError(f"unmerged or duplicate index entry: {path}")
        entries[path] = (mode, object_id)
    return entries


def git_blob_digests(root: Path, object_ids: Iterable[str]) -> dict[str, tuple[int, str]]:
    ordered = sorted(set(object_ids))
    if not ordered:
        return {}
    result = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=root,
        input=b"".join(object_id.encode("ascii") + b"\n" for object_id in ordered),
        capture_output=True,
        check=True,
    )
    output = result.stdout
    cursor = 0
    digests: dict[str, tuple[int, str]] = {}
    for expected_id in ordered:
        header_end = output.find(b"\n", cursor)
        if header_end < 0:
            raise ValueError("truncated git cat-file header")
        header = output[cursor:header_end].decode("ascii").split()
        if len(header) != 3 or header[0] != expected_id or header[1] != "blob":
            raise ValueError(f"invalid git blob response: {expected_id}")
        size = int(header[2])
        content_start = header_end + 1
        content_end = content_start + size
        if content_end >= len(output) or output[content_end:content_end + 1] != b"\n":
            raise ValueError(f"truncated git blob response: {expected_id}")
        content = output[content_start:content_end]
        digests[expected_id] = (size, hashlib.sha256(content).hexdigest())
        cursor = content_end + 1
    if cursor != len(output):
        raise ValueError("unexpected trailing git cat-file output")
    return digests


def link_entries(root: Path) -> dict[str, set[str]]:
    links: dict[str, set[str]] = {}
    for current, directories, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if current_path == root:
            directories[:] = [name for name in directories if name != ".git"]
        for name in list(directories) + files:
            path = current_path / name
            categories: set[str] = set()
            try:
                if path.is_symlink():
                    categories.add("symlink")
                if hasattr(path, "is_junction") and path.is_junction():
                    categories.add("junction")
                attributes = path.lstat().st_file_attributes
                if attributes & 0x400:
                    categories.add("reparse")
            except (AttributeError, FileNotFoundError, OSError):
                continue
            if categories:
                relative = path.relative_to(root).as_posix()
                links[relative] = categories
                if name in directories:
                    directories.remove(name)
    return links


def is_generated(path: str) -> bool:
    lowered = path.lower()
    return any(
        (
            "/__pycache__/" in f"/{lowered}",
            lowered.endswith((".pyc", ".pyo", ".tmp")),
            lowered.startswith("docs/upgrades/20260822-s0-current-"),
        )
    )


def disposition(path: str, categories: set[str]) -> dict[str, str]:
    top = path.split("/", 1)[0]
    if "ignored" in categories:
        if "/__pycache__/" in f"/{path}" or path.endswith((".pyc", ".pyo")):
            return decision("delete", "build", "none", "ignored-cache scan", "rebuildable bytecode cache")
        if path.startswith(".planning/"):
            return decision("keep", "engineering-session", "goal recovery", "git check-ignore", "local recovery ledger; excluded from commits")
        if path.startswith(".workbuddy/automations/") or path == ".nightly-triage-state.json":
            return decision("archive", "host-governance", "legacy evidence", "retirement receipt", "retired automation state; never production input")
        return decision("investigate", "repository-owner", "none", "S0 live inventory", "ignored asset requires explicit later removal or retention decision")
    if path in {"LICENSE", ".gitignore"}:
        return decision("keep", "repository-owner", "repository", "Full gate", "current repository control asset")
    if path == "docs/CHANGELOG.md" or path.startswith("docs/upgrades/20260822-s0-current-"):
        return decision("keep", "governance", "current fact source", "S0 verifier", "current governed record")
    if path == "docs/changelog-archive/external-material-source-ledger-pre-s5.jsonl" or path == "CONSTRUCTION-REPORT.md":
        return decision("keep", "governance", "current verifier", "Full gate", "retained evidence has an active verification consumer")
    if path == "SKILL.md":
        return decision("delete", "runtime-architecture", "none", "G9 reachability", "root Skill is a legacy public execution surface")
    if path in {"plugin.json", "benchmark-scenarios.jsonl"}:
        return decision("migrate", "release" if path == "plugin.json" else "acceptance", "sealed package" if path == "plugin.json" else "evaluator store", "WB/G gates", "target architecture requires a new single authority")
    if path in {"AGENTS.md", "README.md", "install.ps1", "uninstall.ps1", "requirements.txt", "verify.ps1"}:
        return decision("rewrite", "repository-owner", "production engineering", "Full and production gates", "must align with the one-shot WorkBuddy production contract")
    if top in {".github", ".githooks", "agents", "commands", "tests"}:
        return decision("rewrite", "runtime-architecture", "build/runtime verification", "Full gate", "active surface must be generated or verified from closed contracts")
    if top == "docs":
        return decision("rewrite", "governance", "operators and engineers", "documentation drift gate", "active documentation must state current WorkBuddy facts only")
    if top in {"evidence", "experience", "experts", "internal", "playbooks", "profile", "skills"}:
        return decision("migrate", "practice-governance", "manuals or closed runtime contracts", "G7/G9", "legacy knowledge/runtime mixture must be split and consumed by the new authority")
    if top == "templates":
        return decision("investigate", "document-owner", "FinalizationService", "template authenticity gate", "no template becomes production-active without real path/hash/type/slot authorization")
    if top in {"rules", "scripts"}:
        return decision("rewrite", "runtime-architecture", "Core and verifiers", "schema/generator gates", "machine policy must move to closed single-source contracts")
    if top == "tools":
        if path.startswith("tools/inventory/"):
            return decision("keep", "governance", "S0 verifier", "S0 verifier", "deterministic inventory builder")
        return decision("migrate" if "/workflow-tools/" in path or "/external-engines/" in path or "/legal-data/" in path else "rewrite", "runtime-architecture", "single Core or governed tool port", "affected/full gates", "legacy tool surface requires owner and target consumer closure")
    return decision("investigate", "repository-owner", "pending", "S0 disposition review", "classified for explicit terminal disposition in its owning wave")


def decision(action: str, owner: str, consumer: str, validation: str, reason: str) -> dict[str, str]:
    if action not in ALLOWED_ACTIONS:
        raise ValueError(action)
    return {"action": action, "owner": owner, "consumer": consumer, "validation": validation, "reason": reason}


def digest_path(path: Path) -> tuple[int, str | None]:
    if path.is_symlink():
        raw = os.readlink(path).encode("utf-8")
        return len(raw), hashlib.sha256(raw).hexdigest()
    if not path.is_file():
        return 0, None
    hasher = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            size += len(chunk)
            hasher.update(chunk)
    return size, hasher.hexdigest()


def is_self_describing_output(path: str) -> bool:
    return path.startswith("docs/upgrades/20260822-s0-current-")


def build_inventory(root: Path) -> list[dict[str, Any]]:
    index = git_index(root)
    tracked = set(index)
    untracked = set(git_paths(root, "ls-files", "--others", "--exclude-standard"))
    ignored = set(git_paths(root, "ls-files", "--others", "--ignored", "--exclude-standard"))
    blob_digests = git_blob_digests(root, (object_id for _, object_id in index.values()))
    links = link_entries(root)
    paths = tracked | untracked | ignored | set(links)
    entries: list[dict[str, Any]] = []
    for relative in sorted(paths, key=lambda value: value.encode("utf-8")):
        categories = set(links.get(relative, set()))
        if relative in tracked:
            categories.add("tracked")
        elif relative in ignored:
            categories.add("ignored")
        else:
            categories.add("untracked")
        generated = is_generated(relative)
        if generated:
            categories.add("generated")
        if is_self_describing_output(relative):
            size, sha256 = 0, None
        elif relative in tracked:
            size, sha256 = blob_digests[index[relative][1]]
        else:
            size, sha256 = digest_path(root / Path(relative))
        entries.append(
            {
                "path": relative,
                "categories": sorted(categories),
                "generated": generated,
                "git_mode": index[relative][0] if relative in tracked else None,
                "bytes": size,
                "sha256": sha256,
                "disposition": disposition(relative, categories),
            }
        )
    return entries


def sha256_file(path: Path) -> str | None:
    return digest_path(path)[1] if path.is_file() else None


def count_tree(path: Path) -> tuple[int, int]:
    if not path.is_dir():
        return 0, 0
    files = 0
    directories = 0
    for _current, names, filenames in os.walk(path):
        directories += len(names)
        files += len(filenames)
    return files, directories


def powershell_json(script: str) -> Any:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8-sig",
    )
    return json.loads(completed.stdout)


def build_host_probe(root: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    home = Path.home()
    wb_root = home / ".workbuddy"
    program_files = Path(os.environ["ProgramFiles"]) if os.environ.get("ProgramFiles") else Path(os.environ.get("SystemDrive", "C:")) / "Program Files"
    executable = program_files / "WorkBuddy" / "WorkBuddy.exe"
    escaped_executable = str(executable).replace("'", "''")
    version_info = powershell_json(
        f"$i=Get-Item -LiteralPath '{escaped_executable}';"
        "[pscustomobject]@{file_version=$i.VersionInfo.FileVersion;product_version=$i.VersionInfo.ProductVersion;"
        "process_count=@(Get-Process WorkBuddy -ErrorAction SilentlyContinue).Count}|ConvertTo-Json -Compress"
    ) if executable.is_file() else {"file_version": None, "product_version": None, "process_count": 0}
    settings_path = wb_root / "settings.json"
    registry_path = wb_root / "plugins" / "installed_plugins.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8-sig")) if settings_path.is_file() else {}
    registry = json.loads(registry_path.read_text(encoding="utf-8-sig")) if registry_path.is_file() else {}
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    configured_events = sorted(hooks)
    plugin_map = registry.get("plugins") if isinstance(registry.get("plugins"), dict) else {}
    legal_registry_keys = sorted(key for key in plugin_map if "legal-harness" in key.lower())
    enabled_map = settings.get("enabledPlugins") if isinstance(settings.get("enabledPlugins"), dict) else {}
    legal_enabled_keys = sorted(key for key, enabled in enabled_map.items() if enabled and "legal-harness" in key.lower())
    stale_copy = wb_root / "skills" / "legal-harness"
    stale_files, stale_dirs = count_tree(stale_copy)
    state_root = wb_root / "state" / "legal-harness"
    repo_plugin = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    categories = Counter(category for entry in entries for category in entry["categories"])
    required_missing = sorted(REQUIRED_HOST_EVENTS - set(configured_events))
    block_reasons = [
        "WorkBuddy 5.3.14 is explicitly disallowed by the governing cutover plan because it cannot satisfy the fail-closed hook and restricted-leaf boundary.",
        "legal-harness is absent from the official installed and enabled plugin registries.",
        "a stale user-level skills/legal-harness copy remains outside the official plugin registry and exposes a root SKILL.md.",
        "current configured hook events do not cover the required host event set.",
        "no qualified build is available for a safe temporary-plugin child-session and exact tool-result probe.",
    ]
    head = run(root, "git", "rev-parse", "HEAD").decode().strip()
    # Deterministic observation stamp: the freeze commit's committer time, so a
    # given source_head always yields byte-identical probe output (unified v3
    # determinism gate). Live host facts are compared field-wise by --live.
    commit_time = run(root, "git", "show", "-s", "--format=%cI", head).decode().strip()
    observed_at = datetime.fromisoformat(commit_time).astimezone(timezone.utc).isoformat()
    return {
        "schema_version": "1.0",
        "observed_at": observed_at,
        "source_head": head,
        "overall_status": "CLOSED_BLOCK",
        "releaseable": False,
        "repo_inventory": {
            "entries": len(entries),
            "category_counts": dict(sorted(categories.items())),
            "unclassified": 0,
        },
        "workbuddy": {
            "executable": "<PROGRAM_FILES>/WorkBuddy/WorkBuddy.exe",
            "file_version": version_info.get("file_version"),
            "product_version": version_info.get("product_version"),
            "sha256": sha256_file(executable),
            "process_count": version_info.get("process_count", 0),
            "qualified_for_production": False,
        },
        "repo_plugin_declaration": {
            "manifest": "plugin.json",
            "sha256": sha256_file(root / "plugin.json"),
            "commands": repo_plugin.get("commands", []),
            "agents": repo_plugin.get("agents", []),
            "public_skills": [],
        },
        "official_registry": {
            "path": "<WORKBUDDY_CONFIG_ROOT>/plugins/installed_plugins.json",
            "sha256": sha256_file(registry_path),
            "plugin_count": len(plugin_map),
            "legal_harness_keys": legal_registry_keys,
            "enabled_legal_harness_keys": legal_enabled_keys,
        },
        "legacy_install_copy": {
            "path": "<WORKBUDDY_USER_ROOT>/skills/legal-harness",
            "exists": stale_copy.is_dir(),
            "files": stale_files,
            "directories": stale_dirs,
            "root_skill_present": (stale_copy / "SKILL.md").is_file(),
            "plugin_sha256": sha256_file(stale_copy / "plugin.json"),
            "matches_repo_plugin": sha256_file(stale_copy / "plugin.json") == sha256_file(root / "plugin.json"),
        },
        "hooks": {
            "settings_path": "<WORKBUDDY_CONFIG_ROOT>/settings.json",
            "settings_sha256": sha256_file(settings_path),
            "required_events": sorted(REQUIRED_HOST_EVENTS),
            "configured_events": configured_events,
            "missing_events": required_missing,
            "raw_event_samples": [],
            "probe_status": "NOT_RUN_UNQUALIFIED_BUILD",
        },
        "state": {
            "root": "<LH_LEGAL_STATE_ROOT>",
            "runs": len(list((state_root / "runs").glob("*/"))) if (state_root / "runs").is_dir() else 0,
            "matters": len(list((state_root / "matters").glob("*/"))) if (state_root / "matters").is_dir() else 0,
            "artifacts": len(list((state_root / "artifacts").rglob("*"))) if (state_root / "artifacts").is_dir() else 0,
            "receipts": len([p for p in (state_root / "receipts").rglob("*") if p.is_file()]) if (state_root / "receipts").is_dir() else 0,
        },
        "block_reasons": block_reasons,
        "next_unblock_evidence": [
            "qualified exact WorkBuddy build and executable hash",
            "official install/enable registry entry and sealed installed tree",
            "safe raw samples for every required host event and child-session terminal result",
            "fail-closed hook error/timeout and restricted-leaf mechanical negative tests",
        ],
    }


def parse_plan_requirements(plan_text: str) -> list[tuple[str, str]]:
    requirements: list[tuple[str, str]] = []
    pattern = re.compile(r"^\|\s*((?:D-|P[0-2]-)\d+|WB-\d+|G\d+)\s*([^|]*)\|\s*([^|]+)", re.MULTILINE)
    for match in pattern.finditer(plan_text):
        requirement_id = match.group(1)
        label = " ".join(part.strip() for part in (match.group(2), match.group(3)) if part.strip())
        requirements.append((requirement_id, label))
    section = plan_text.split("## 17. G-1：开工输入就绪", 1)[1].split("## 18.", 1)[0]
    input_index = 0
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4 or cells[0] in {"输入", "---"} or not cells[0]:
            continue
        input_index += 1
        requirements.append((f"G-1-{input_index:02d}", cells[0]))
    return requirements


STAGE_EVIDENCE = {
    "S1": ("docs/upgrades/20260822-s1-contract-generation.md", "rules/contracts/contract-catalog.json", "tools/contracts/generate_contracts.py", "tests/test_s1_contracts.py", "tools/verify/verify-s1-contracts.py"),
    "S2": ("docs/CHANGELOG.md", "tools/workflow-tools/harness/matter_store.py", "tools/workflow-tools/harness/graph_compiler.py", "tests/test_s2_matter_store.py", "tools/verify/verify-s2-state-core.py"),
    "S3": ("docs/upgrades/20260822-s3-host-boundary.md", "tools/workflow-tools/harness/host_adapter.py", "tests/test_s3_host_adapter.py", "tools/verify/verify-s3-host-boundary.py"),
    "S4": ("docs/upgrades/20260822-s4-provider-boundary.md", "tools/workflow-tools/harness/providers.py", "tests/test_s4_providers.py", "tools/verify/verify-s4-providers.py"),
    "S5": ("docs/upgrades/20260823-manuals-direct-production-coverage.json", "rules/manual-routing.yaml", "tools/workflow-tools/harness/manuals.py", "tests/test_s5_manuals_observer.py", "tools/verify/verify-s5-manuals-observer.py"),
    "S6": ("docs/upgrades/20260822-s6-qc-word-finalization.md", "tools/workflow-tools/harness/finalization.py", "tests/test_s6_qc_finalization.py", "tools/verify/verify-s6-qc-finalization.py"),
    "S7": ("docs/upgrades/20260822-s7-release-supply-chain.md", "tools/release/production_release.py", "tests/test_s7_release.py", "tools/verify/verify-s7-release.py"),
    "S8": ("docs/upgrades/20260822-s8-isolated-workbuddy.md", "tools/acceptance/isolation_runner.py", "tests/test_s8_isolation.py", "tools/verify/verify-s8-isolation.py"),
    "S9": ("docs/upgrades/20260822-s9-acceptance.md", "tools/acceptance/acceptance_runner.py", "tests/test_s9_acceptance.py", "tools/verify/verify-s9-acceptance.py"),
    "S10": ("docs/upgrades/20260822-s10-activation-controller.md", "tools/activation/activation_controller.py", "tests/test_s10_activation.py", "tools/verify/verify-s10-activation.py"),
}


def load_closure(root: Path) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    value = json.loads((root / "rules/requirement-closure.json").read_bytes())
    stages: dict[str, str] = {}
    for stage, ids in value["stage_assignment"].items():
        for requirement_id in ids:
            if requirement_id in stages:
                raise ValueError(f"duplicate requirement closure: {requirement_id}")
            stages[requirement_id] = stage
    return stages, value["external_closed_block"], value["waves"]


def route_trace(requirement_id: str, closure: tuple[dict[str, str], dict[str, str], dict[str, str]] | None = None) -> dict[str, Any]:
    if requirement_id.startswith("D-"):
        stage = "S0"
        status = "governing"
    elif requirement_id.startswith("WB-"):
        stage = "S3" if requirement_id not in {"WB-0", "WB-1"} else "S0"
        status = "closed_block_external"
    elif requirement_id.startswith("G-1-"):
        stage = "S0"
        status = "closed_block_external"
    elif requirement_id.startswith("G"):
        stage = f"S{min(int(requirement_id[1:]) + 1, 10)}"
        status = "closed_block_external"
    elif requirement_id.startswith("P0-"):
        if closure is None or requirement_id not in closure[0]:
            raise ValueError(f"missing requirement closure: {requirement_id}")
        stage = closure[0][requirement_id]
        status = "closed_block_external" if requirement_id in closure[1] else "completed_local"
    elif requirement_id.startswith("P1-"):
        if closure is None or requirement_id not in closure[0]:
            raise ValueError(f"missing requirement closure: {requirement_id}")
        stage = closure[0][requirement_id]
        status = "closed_block_external" if requirement_id in closure[1] else "completed_local"
    else:
        if closure is None or requirement_id not in closure[0]:
            raise ValueError(f"missing requirement closure: {requirement_id}")
        stage = closure[0][requirement_id]
        status = "closed_block_external" if requirement_id in closure[1] else "completed_local"
    gate = requirement_id if requirement_id.startswith(("WB-", "G")) else "planned:G0-G9"
    if requirement_id.startswith(("P0-", "P1-", "P2-")):
        evidence = STAGE_EVIDENCE[stage]
        return {"stage": stage, "files": [evidence[0]], "schemas": ["rules/contracts/contract-catalog.json"],
                "implementation": [evidence[1]], "tests": [evidence[-2]], "gate": [evidence[-1]],
                "receipt": [evidence[0]], "status": status}
    if requirement_id.startswith(("WB-", "G")):
        return {"stage": stage, "files": ["rules/current-readiness.json"], "schemas": ["rules/contracts/production-gate-report.schema.json"],
                "implementation": ["tools/activation/activation_controller.py"], "tests": ["tests/test_s10_activation.py"],
                "gate": [gate], "receipt": ["rules/current-readiness.json"], "status": status}
    return {
        "stage": stage,
        "files": ["docs/upgrades/20260819-production-one-shot-cutover-plan.md", f"planned:{stage}/implementation"],
        "schemas": [f"planned:{stage}/closed-schema"],
        "implementation": [f"planned:{stage}/single-authority"],
        "tests": [f"planned:{stage}/positive-negative-tests"],
        "gate": [gate],
        "receipt": [f"pending:receipts/{requirement_id}.json"],
        "status": status,
    }


def build_traceability(root: Path) -> list[dict[str, Any]]:
    plan_path = root / "docs" / "upgrades" / "20260819-production-one-shot-cutover-plan.md"
    requirements = parse_plan_requirements(plan_path.read_text(encoding="utf-8"))
    closure = load_closure(root)
    rows: list[dict[str, Any]] = []
    for requirement_id, requirement in requirements:
        row = {"requirement_id": requirement_id, "requirement": requirement, **route_trace(requirement_id, closure)}
        rows.append(row)
    s0_rows = [
        ("S0-01", "dynamic tracked/untracked/ignored denominator"),
        ("S0-02", "generated/symlink/junction/reparse classification"),
        ("S0-03", "per-asset disposition with owner consumer validation and reason"),
        ("S0-04", "requirement to receipt traceability matrix"),
        ("S0-05", "current WorkBuddy build/plugin/hook/agent/registry/state/install probe"),
        ("S0-06", "legacy reports are discovery only"),
        ("S0-07", "zero unclassified assets"),
    ]
    for requirement_id, requirement in s0_rows:
        rows.append(
            {
                "requirement_id": requirement_id,
                "requirement": requirement,
                "stage": "S0",
                "files": ["docs/upgrades/20260822-s0-current-disposition.jsonl", "docs/upgrades/20260822-s0-current-host-probe.json"],
                "schemas": ["rules/contracts/s0-disposition-entry.schema.json", "rules/contracts/production-requirement-trace.schema.json"],
                "implementation": ["tools/inventory/build_s0_fact_freeze.py"],
                "tests": ["tools/verify/verify-s0-fact-freeze.py"],
                "gate": ["S0-FACT-FREEZE"],
                "receipt": ["docs/upgrades/20260822-s0-current-summary.json"],
                "status": "closed_block" if requirement_id == "S0-05" else "completed",
            }
        )
    for stage_number in range(1, 11):
        stage = f"S{stage_number}"
        rows.append(
            {
                "requirement_id": f"{stage}-WAVE",
                "requirement": f"complete all locally implementable {stage} work and close external gaps honestly",
                "stage": stage,
                "files": [STAGE_EVIDENCE[stage][0]],
                "schemas": ["rules/contracts/contract-catalog.json"],
                "implementation": [STAGE_EVIDENCE[stage][1]],
                "tests": [STAGE_EVIDENCE[stage][-2]],
                "gate": [STAGE_EVIDENCE[stage][-1]],
                "receipt": [STAGE_EVIDENCE[stage][0]],
                "status": closure[2][stage],
            }
        )
    return sorted(rows, key=lambda row: row["requirement_id"])


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows), encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root = args.repo_root.resolve()
    output_root = root / "docs" / "upgrades"
    inventory = build_inventory(root)
    traceability = build_traceability(root)
    write_jsonl(output_root / "20260822-s0-current-disposition.jsonl", inventory)
    write_jsonl(output_root / "20260822-s0-current-traceability.jsonl", traceability)
    host_probe = build_host_probe(root, inventory)
    (output_root / "20260822-s0-current-host-probe.json").write_text(
        json.dumps(host_probe, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    categories = Counter(category for entry in inventory for category in entry["categories"])
    actions = Counter(entry["disposition"]["action"] for entry in inventory)
    summary = {
        "schema_version": "1.0",
        "source_head": host_probe["source_head"],
        "generated_at": host_probe["observed_at"],
        "asset_entries": len(inventory),
        "category_counts": dict(sorted(categories.items())),
        "action_counts": dict(sorted(actions.items())),
        "traceability_rows": len(traceability),
        "unclassified": 0,
        "host_status": host_probe["overall_status"],
        "releaseable": False,
    }
    (output_root / "20260822-s0-current-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
