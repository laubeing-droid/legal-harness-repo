#!/usr/bin/env python3
"""Verify deterministic plain packaging, exact allowlist and CI wiring.

SPLIT-LOCAL-3: no signing envelope, no installer ledger, no repository commit
broker and no production-gate registry. What must still hold: the three plugin
manifests bite together, the package allowlist is exact and matches the tree,
the dependency locks stay hash-pinned and CI wiring stays digest-pinned.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/release"))

from production_release import ReleaseError, _dependencies  # noqa: E402

errors: list[str] = []


def require(condition: bool, message: str) -> None:
    if not condition:
        errors.append(message)


require(not (ROOT / "tools/release/build-open-source.py").exists(), "legacy_open_source_builder_present")
require(not (ROOT / "tools/release/installer_service.py").exists(), "retired_installer_service_present")
require(not (ROOT / "tools/release/repository_commit_broker.py").exists(), "retired_commit_broker_present")
required = [
    ".codebuddy-plugin/plugin.json", ".codebuddy-plugin/marketplace.json", "NOTICE", "requirements.lock",
    "requirements-audit.lock",
    "rules/package-allowlist.json", "rules/windows-broker-service.json",
    "tools/release/production_release.py",
]
for path in required:
    require((ROOT / path).is_file(), f"missing:{path}")

root_plugin = json.loads((ROOT / "plugin.json").read_bytes())
plugin = json.loads((ROOT / ".codebuddy-plugin/plugin.json").read_bytes())
marketplace = json.loads((ROOT / ".codebuddy-plugin/marketplace.json").read_bytes())
require(root_plugin.get("version") == plugin.get("version"), "plugin_version_drift")
require(len(plugin.get("commands", [])) == 1 and len(plugin.get("agents", [])) == 5 and plugin.get("skills") == [], "marketplace_surface_not_1_5_0")
require(root_plugin.get("name") == plugin.get("name") == "legal-harness", "plugin_name_drift")
require(root_plugin.get("defaultEnabled") is False, "plugin_default_enable_not_closed")
require(root_plugin.get("commands") == [Path(path).stem for path in plugin.get("commands", [])], "plugin_command_surface_drift")
require(root_plugin.get("agents") == [Path(path).stem for path in plugin.get("agents", [])], "plugin_agent_surface_drift")
require(root_plugin.get("marketplaceManifest") == ".codebuddy-plugin/marketplace.json", "plugin_marketplace_manifest_drift")
require(root_plugin.get("marketplaceName") == marketplace.get("name"), "plugin_marketplace_name_drift")
require(
    marketplace.get("plugins") == [{
        "name": root_plugin.get("name"),
        "description": plugin.get("description"),
        "source": "./",
        "version": plugin.get("version"),
    }],
    "workbuddy_marketplace_binding_drift",
)
require(marketplace.get("description") == "Legal Harness local production marketplace", "marketplace_description_drift")
require(marketplace.get("metadata") == {"version": plugin.get("version")}, "marketplace_version_drift")
require("schemaVersion" not in plugin and "schemaVersion" not in marketplace, "candidate_schema_marker_present")
require("protocol_status" not in marketplace, "candidate_protocol_marker_present")

policy = json.loads((ROOT / "rules/package-allowlist.json").read_bytes())
require("tests/" in policy["forbidden_prefixes"] and "docs/" in policy["forbidden_prefixes"] and ".git/" in policy["forbidden_prefixes"], "package_forbidden_surface_incomplete")
exact_files = policy.get("exact_files", [])
require(policy.get("prefixes") == [], "package_allowlist_not_exact_only")
require(isinstance(exact_files, list) and exact_files == sorted(exact_files) and len(exact_files) == len(set(exact_files)), "package_exact_files_not_sorted_unique")
require(len({str(path).casefold() for path in exact_files}) == len(exact_files), "package_exact_files_case_collision")
require(not any(str(path).endswith("/") or str(path).startswith(("tests/", "docs/", ".git/")) for path in exact_files), "package_exact_file_invalid")
require(all((ROOT / str(path)).is_file() for path in exact_files), "package_exact_file_missing")
for retired_path in [
    "rules/production-gates.yaml",
    "rules/contracts/acceptance-evidence.schema.json",
    "rules/contracts/activation-command.schema.json",
    "tools/activation/activation_controller.py",
    "tools/release/installer_service.py",
]:
    require(retired_path not in exact_files, f"package_allowlist_lists_retired_path:{retired_path}")
for required_path in [
    "rules/package-allowlist.json",
    "requirements.lock",
    "rules/contracts/qc-receipt.schema.json",
    "tools/release/production_release.py",
    "tools/workflow-tools/harness/workbuddy_yaml.py",
]:
    require(required_path in exact_files, f"package_exact_file_required:{required_path}")


def module_candidates(base: PurePosixPath, module: str) -> set[str]:
    module_path = base.joinpath(*module.split("."))
    return {f"{module_path.as_posix()}.py", f"{module_path.as_posix()}/__init__.py"}


exact_set = set(exact_files)
absolute_roots = {
    "harness": PurePosixPath("tools/workflow-tools/harness"),
    "automation_retirement_guard": PurePosixPath("tools/workflow-tools/automation_retirement_guard"),
    "production_release": PurePosixPath("tools/release/production_release"),
}
for source in [path for path in exact_files if str(path).endswith(".py")]:
    tree = ast.parse((ROOT / source).read_text(encoding="utf-8"), filename=source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        candidates: set[str] = set()
        if node.level:
            base = PurePosixPath(source).parent
            for _ in range(node.level - 1):
                base = base.parent
            if node.module:
                candidates = module_candidates(base, node.module)
            else:
                for alias in node.names:
                    candidates.update(module_candidates(base, alias.name))
        elif node.module:
            root, _, suffix = node.module.partition(".")
            mapped = absolute_roots.get(root)
            if mapped is not None:
                candidates = module_candidates(mapped.parent, mapped.name + (f".{suffix}" if suffix else ""))
        if candidates:
            require(bool(candidates & exact_set), f"package_internal_import_missing:{source}:{sorted(candidates)}")

lock = (ROOT / "requirements.lock").read_bytes()
try:
    components = _dependencies(lock)
except ReleaseError as exc:
    errors.append(f"dependency_lock_invalid:{exc}")
    components = []
versions = {str(component.get("name")): str(component.get("version")) for component in components}
require(set(versions) == {"cffi", "cryptography", "lxml", "pycparser", "pypdf", "python-docx", "typing-extensions", "tzdata"}, f"dependency_lock_closure_drift:{sorted(versions)}")
require(versions.get("cryptography") == "50.0.0", "cryptography_not_pinned_to_50")
require(versions.get("tzdata") == "2026.3", "tzdata_not_pinned_to_2026_3")
require(all(component.get("hashes") for component in components), "dependency_hashes_missing")
requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
require("cryptography>=50.0,<51" in requirements, "cryptography_source_range_not_50")
require("tzdata>=2026.3,<2027" in requirements, "tzdata_source_range_not_2026")

try:
    audit_components = _dependencies((ROOT / "requirements-audit.lock").read_bytes())
except ReleaseError as exc:
    errors.append(f"audit_dependency_lock_invalid:{exc}")
    audit_components = []
audit_versions = {str(component.get("name")): str(component.get("version")) for component in audit_components}
expected_audit_projects = {
    "boolean-py", "cachecontrol", "certifi", "charset-normalizer", "cyclonedx-python-lib",
    "defusedxml", "filelock", "idna", "license-expression", "markdown-it-py", "mdurl",
    "msgpack", "packageurl-python", "packaging", "pip", "pip-api", "pip-audit",
    "pip-requirements-parser", "platformdirs", "py-serializable", "pygments", "pyparsing",
    "requests", "rich", "sortedcontainers", "tomli", "tomli-w", "typing-extensions", "urllib3",
}
require(set(audit_versions) == expected_audit_projects, f"audit_dependency_lock_closure_drift:{sorted(audit_versions)}")
require(audit_versions.get("pip-audit") == "2.10.1", "pip_audit_not_exactly_pinned")
require(all(component.get("hashes") for component in audit_components), "audit_dependency_hashes_missing")
require("requirements-audit.lock" not in exact_files, "audit_tool_lock_must_not_ship_in_production_package")

import sys as _sys
_sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools/release"))
import production_release as _release_module

for surface in (
    "_verify_archive_contract", "_validate_package_path", "_selected",
    "_dependencies", "build", "verify", "canonical", "ReleaseError",
):
    if not hasattr(_release_module, surface):
        errors.append(f"release_surface_missing:{surface}")
for retired_surface in ("release_key_id", "_canonical_envelope", "Ed25519PrivateKey", "SBOM", "PROVENANCE"):
    if hasattr(_release_module, retired_surface) or retired_surface in _release_module.__doc__ or retired_surface in (ROOT / "tools/release/production_release.py").read_text(encoding="utf-8"):
        errors.append(f"retired_release_machinery_present:{retired_surface}")

install_text = (ROOT / "install.ps1").read_text(encoding="utf-8")
require("pip install -e" in install_text and "installer_service" not in install_text, "install_not_plain_editable")
uninstall_text = (ROOT / "uninstall.ps1").read_text(encoding="utf-8")
require("pip uninstall" in uninstall_text, "uninstall_not_plain")
require("保留（未删除）外部状态与个人数据" in uninstall_text and "LH_LEGAL_STATE_ROOT" in uninstall_text, "uninstall_does_not_preserve_external_state")

workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
require("offline-full:" in workflow and "supply-chain:" in workflow, "ci_required_jobs_missing")
require("requirements.lock" in workflow and "requirements-audit.lock" in workflow and "tests.test_s7_release" in workflow, "ci_supply_chain_not_wired")
require("windows-latest" not in workflow and workflow.count("runs-on: windows-2025") == 2, "ci_windows_generation_not_fixed")
require(workflow.count("pip install --require-hashes -r requirements.lock") == 2, "ci_hash_install_not_closed")
require("internal-be-careful-allow-failure" not in workflow and "continue-on-error" not in workflow, "ci_vulnerability_gate_allows_failure")
require("pypa/gh-action-pip-audit" not in workflow, "ci_floating_pip_audit_action_present")
for marker in [
    "python -m venv $AuditVenv",
    "pip install --require-hashes --only-binary=:all: -r requirements-audit.lock",
    "-m pip_audit -r requirements.lock --require-hashes --no-deps --disable-pip --strict",
]:
    require(marker in workflow, f"ci_hash_locked_audit_tool_missing:{marker}")
expected_actions = {
    "actions/checkout": "11d5960a326750d5838078e36cf38b85af677262",
    "actions/setup-python": "a26af69be951a213d495a4c3e4e4022e16d87065",
}
action_rows = re.findall(r"(?m)^\s*-?\s*uses:\s*([^@\s]+)@([^\s#]+)", workflow)
require(bool(action_rows), "ci_actions_missing")
for action, revision in action_rows:
    require(expected_actions.get(action) == revision and re.fullmatch(r"[0-9a-f]{40}", revision) is not None,
            f"ci_action_not_digest_pinned:{action}@{revision}")
require(set(action for action, _ in action_rows) == set(expected_actions), "ci_action_surface_drift")

prepush = (ROOT / ".githooks/pre-push").read_text(encoding="utf-8")
for marker in [
    "while IFS=' ' read -r local_ref local_sha remote_ref remote_sha extra",
    '"refs/heads/master"',
    'local_sha" != "$head_sha',
    "worktree add --detach",
    '"$audit_tree/verify.ps1" -Full',
    '"$audit_tree/tools/verify/verify-publication-sanitization.py"',
    '"$audit_tree/tools/verify/verify-s7-release.py"',
]:
    require(marker in prepush, f"prepush_outgoing_ref_binding_missing:{marker}")
verify_gate = (ROOT / "verify.ps1").read_text(encoding="utf-8")
for marker in ["diff --check", "diff --cached --check", "diff-tree --check --root -r -m --no-commit-id HEAD"]:
    require(marker in verify_gate, f"git_whitespace_gate_missing:{marker}")

test_text = (ROOT / "tests/test_s7_release.py").read_text(encoding="utf-8")
for marker in [
    "test_allowlist_is_exact_only_and_suffix_files_do_not_land",
    "test_repository_allowlist_matches_tracked_tree",
    "test_nul_tree_parser_preserves_newline_and_selected_mode_is_rejected",
    "test_lock_requires_exact_pins_unique_projects_and_sha256_hashes",
    "test_archive_manifest_sums_and_member_sets_must_be_identical",
    "test_windows_unsafe_package_paths_are_rejected",
    "test_builder_ignores_git_replace_objects",
    "test_builder_fixed_commit_ignores_inherited_git_environment",
    "test_two_clean_builds_are_byte_identical_and_source_is_bound",
    "test_build_refuses_output_inside_repository_and_overwrite",
]:
    require(marker in test_text, f"packaging_negative_test_missing:{marker}")

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print("[OK] S7 exact package, deterministic plain build, hashed dependency closure and digest-pinned CI")
