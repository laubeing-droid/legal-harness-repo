#!/usr/bin/env python3
"""Verify the packaged runtime reads only the closed environment contract."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "rules/runtime-environment.json"
RUNTIME_FILES = [
    ROOT / "skills/legal-harness/run_harness.py",
    ROOT / "tools/workflow-tools/automation_retirement_guard.py",
    ROOT / "targets/workbuddy/composition.py",
    ROOT / "src/legal_harness/governance/keys.py",
    ROOT / "src/legal_harness/sanitization/trust.py",
    ROOT / "src/legal_harness/application/service.py",
    ROOT / "src/legal_harness/word_template.py",
    *sorted((ROOT / "src/legal_harness_adapters/workbuddy_v1").glob("*.py")),
    *sorted((ROOT / "tools/workflow-tools/harness").glob("*.py")),
]
EXPECTED_FIELDS = {"name", "value_kind", "required", "consumer", "default_behavior"}
EXPECTED_NAMES = {
    "LH_ACTIVATION_PUBLISHER_VERIFY_KEY",
    "LH_AUTOMATION_RETIREMENT_POLICY",
    "LH_CORE_SEAL_KEY",
    "LH_HOST_BROKER_VERIFY_KEY",
    "LH_INCIDENT_AUTHORITY_VERIFY_KEY",
    "LH_KNOWLEDGE_PROVIDER_ROOT",
    "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY",
    "LH_LEGAL_MATERIAL_ROOT",
    "LH_LEGAL_STATE_ROOT",
    "LH_WORD_TEMPLATE_ROOT",
    "LH_SANITIZATION_PROVIDER_ALLOWLIST",
    "LH_SANITIZATION_TRUST_ROOT",
    "LH_SANITIZED_BUNDLE_ROOT",
    "LH_WORKBUDDY_BROKER_VERIFY_KEY",
    "LH_WORKBUDDY_DB",
    "LH_WORKBUDDY_PLUGIN_ROOT",
    "WORKBUDDY_PLUGIN_ROOT",
}
EXPECTED_KINDS = {
    "LH_ACTIVATION_PUBLISHER_VERIFY_KEY": "absolute_protected_file_path",
    "LH_AUTOMATION_RETIREMENT_POLICY": "absolute_file_path",
    "LH_CORE_SEAL_KEY": "absolute_protected_file_path",
    "LH_HOST_BROKER_VERIFY_KEY": "absolute_protected_file_path",
    "LH_INCIDENT_AUTHORITY_VERIFY_KEY": "absolute_protected_file_path",
    "LH_KNOWLEDGE_PROVIDER_ROOT": "absolute_directory_path",
    "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY": "absolute_file_path",
    "LH_LEGAL_MATERIAL_ROOT": "absolute_directory_path",
    "LH_LEGAL_STATE_ROOT": "absolute_directory_path",
    "LH_WORD_TEMPLATE_ROOT": "absolute_directory_path",
    "LH_SANITIZATION_PROVIDER_ALLOWLIST": "absolute_file_path",
    "LH_SANITIZATION_TRUST_ROOT": "absolute_directory_path",
    "LH_SANITIZED_BUNDLE_ROOT": "absolute_directory_path",
    "LH_WORKBUDDY_BROKER_VERIFY_KEY": "absolute_protected_file_path",
    "LH_WORKBUDDY_DB": "absolute_file_path",
    "LH_WORKBUDDY_PLUGIN_ROOT": "absolute_directory_path",
    "WORKBUDDY_PLUGIN_ROOT": "absolute_directory_path",
}
ENV_NAME = re.compile(r"^(?:LH_[A-Z0-9_]+|WORKBUDDY_[A-Z0-9_]+)$")
PLATFORM_ENVIRONMENT_NAMES = {"ProgramFiles", "SystemDrive"}
errors: list[str] = []


def fail(message: str) -> None:
    errors.append(message)


def environment_reads(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    forbidden_markers = ("LH_CONTRACT" + "_TEST", "contract" + "_test")
    if any(marker in text for marker in forbidden_markers):
        fail(f"production_test_bypass_marker:{path.relative_to(ROOT).as_posix()}")
    tree = ast.parse(text, filename=str(path))
    validated_environment_helper_ranges = [
        (node.lineno, node.end_lineno or node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in {"load_protected_key", "read_protected_key", "_environment_file"}
    ]
    constants: dict[str, str] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and isinstance(getattr(node, "value", None), ast.Constant)
            and isinstance(node.value.value, str)
            and ENV_NAME.fullmatch(node.value.value)
        ):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value
    reads: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        is_environment_get = (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "__getitem__"}
            and isinstance(node.func.value, ast.Attribute)
            and isinstance(node.func.value.value, ast.Name)
            and node.func.value.value.id == "os"
            and node.func.value.attr == "environ"
        )
        is_contract_helper = (
            isinstance(node.func, ast.Name)
            and node.func.id in {"load_protected_key", "read_protected_key", "_environment_file"}
        )
        if not (is_environment_get or is_contract_helper):
            continue
        argument = node.args[0]
        if (
            (is_environment_get or is_contract_helper)
            and isinstance(argument, ast.Name) and argument.id == "environment_name"
            and any(start <= node.lineno <= end for start, end in validated_environment_helper_ranges)
        ):
            continue
        value = argument.value if isinstance(argument, ast.Constant) and isinstance(argument.value, str) else constants.get(argument.id) if isinstance(argument, ast.Name) else None
        if value in PLATFORM_ENVIRONMENT_NAMES:
            continue
        if value is None or not ENV_NAME.fullmatch(value):
            fail(f"dynamic_environment_name:{path.relative_to(ROOT).as_posix()}:{getattr(node, 'lineno', 0)}")
        else:
            reads.add(value)
    return reads


def dynamic_path_semantics() -> None:
    wrapper_path = ROOT / "skills/legal-harness/run_harness.py"
    specification = importlib.util.spec_from_file_location(
        "runtime_environment_wrapper_probe", wrapper_path,
    )
    if specification is None or specification.loader is None:
        fail("runtime_environment_wrapper_import_failed")
        return
    wrapper = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = wrapper
    specification.loader.exec_module(wrapper)

    workflow_root = ROOT / "tools/workflow-tools"
    sys.path.insert(0, str(workflow_root))
    try:
        from automation_retirement_guard import (  # noqa: PLC0415
            AutomationRetirementRejected,
            enforce_retirement,
        )
        from harness.host_adapter import HostAdapterUnavailable, load_protected_key  # noqa: PLC0415
        from harness.public_entry import local_knowledge_provider, material_root, state_root  # noqa: PLC0415
        from harness.word_template import WordTemplateError, template_root_from_env  # noqa: PLC0415
    except ImportError as error:
        fail(f"runtime_environment_consumer_import_failed:{type(error).__name__}")
        return

    with patch.dict(os.environ, {"WORKBUDDY_PLUGIN_ROOT": "relative/plugin"}, clear=False):
        try:
            wrapper.plugin_root()
        except wrapper.RuntimePathError:
            pass
        else:
            fail("runtime_environment_relative_plugin_root_accepted")

    with patch.dict(os.environ, {"LH_WORD_TEMPLATE_ROOT": "relative/templates"}, clear=False):
        try:
            template_root_from_env()
        except WordTemplateError:
            pass
        else:
            fail("runtime_environment_relative_template_root_accepted")

    with patch.dict(os.environ, {"LH_LEGAL_STATE_ROOT": "relative/state"}, clear=False):
        try:
            state_root()
        except ValueError:
            pass
        else:
            fail("runtime_environment_relative_state_root_accepted")

    with patch.dict(os.environ, {"LH_LEGAL_MATERIAL_ROOT": "relative/materials"}, clear=False):
        try:
            material_root()
        except ValueError:
            pass
        else:
            fail("runtime_environment_relative_material_root_accepted")

    with patch.dict(os.environ, {
        "LH_KNOWLEDGE_PROVIDER_ROOT": "relative/knowledge",
        "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY": "relative/key",
    }, clear=False):
        try:
            local_knowledge_provider()
        except ValueError:
            pass
        else:
            fail("runtime_environment_relative_knowledge_provider_path_accepted")

    with patch.dict(
        os.environ,
        {"LH_LEGAL_STATE_ROOT": str(ROOT.parent), "LH_HOST_BROKER_VERIFY_KEY": "relative/key"},
        clear=False,
    ):
        try:
            load_protected_key("LH_HOST_BROKER_VERIFY_KEY")
        except HostAdapterUnavailable:
            pass
        else:
            fail("runtime_environment_relative_protected_key_accepted")

    with patch.dict(
        os.environ,
        {
            "LH_AUTOMATION_RETIREMENT_POLICY": "relative/policy.json",
            "LH_WORKBUDDY_DB": "relative/workbuddy.db",
        },
        clear=False,
    ):
        try:
            enforce_retirement()
        except AutomationRetirementRejected:
            pass
        else:
            fail("runtime_environment_relative_automation_path_accepted")

    with tempfile.TemporaryDirectory() as temporary:
        plugin = Path(temporary) / "legal-harness"
        plugin.mkdir()
        with patch.dict(
            os.environ,
            {
                "WORKBUDDY_PLUGIN_ROOT": str(plugin),
                "LH_LEGAL_STATE_ROOT": str(plugin / "state"),
            },
            clear=False,
        ):
            try:
                wrapper.plugin_root()
            except wrapper.RuntimePathError:
                pass
            else:
                fail("runtime_environment_plugin_state_overlap_accepted")


try:
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError) as error:
    fail(f"runtime_environment_contract_unreadable:{error}")
    contract = {}

if set(contract) != {"schema_version", "variables"} or contract.get("schema_version") != "1.0":
    fail("runtime_environment_contract_fields_not_closed")
rows = contract.get("variables", [])
if not isinstance(rows, list) or any(not isinstance(row, dict) or set(row) != EXPECTED_FIELDS for row in rows):
    fail("runtime_environment_variable_fields_not_closed")
    rows = []
names = [str(row["name"]) for row in rows]
if names != sorted(names) or len(names) != len(set(names)) or set(names) != EXPECTED_NAMES:
    fail(f"runtime_environment_name_set_drift:{names}")
if any(type(row["required"]) is not bool or not str(row["consumer"]).strip() or not str(row["default_behavior"]).strip() for row in rows):
    fail("runtime_environment_variable_values_invalid")
if any(row["value_kind"] not in {"absolute_file_path", "absolute_directory_path", "absolute_protected_file_path"} for row in rows):
    fail("runtime_environment_value_kind_invalid")
if {str(row["name"]): str(row["value_kind"]) for row in rows} != EXPECTED_KINDS:
    fail("runtime_environment_value_kind_mapping_drift")

observed: set[str] = set()
for runtime_file in RUNTIME_FILES:
    observed.update(environment_reads(runtime_file))
if observed != EXPECTED_NAMES:
    fail(f"runtime_environment_consumers_drift:{sorted(observed)}")

source_markers = {
    "skills/legal-harness/run_harness.py": (
        "candidate.is_absolute()", "_has_link_component(candidate)",
        "plugin_and_state_roots_must_be_physically_separate",
    ),
    "src/legal_harness/word_template.py": (
        "candidate.is_absolute()", "has_link_component(candidate)", "candidate.is_dir()",
    ),
    "targets/workbuddy/composition.py": (
        "candidate.is_absolute()", "_has_link_component(candidate)",
        "legal_state_root_not_physically_separated",
    ),
    "src/legal_harness/governance/keys.py": (
        "candidate.is_absolute()", "has_link_component(candidate)",
        "outside_protected_credentials", "path.is_file()",
    ),
    "src/legal_harness_adapters/workbuddy_v1/adapter.py": (
        "read_protected_key(environment_name)", "HostAdapterUnavailable(str(error))",
    ),
    "tools/workflow-tools/automation_retirement_guard.py": (
        "candidate.is_absolute()", "has_link_component(candidate)", "candidate.is_file()",
    ),
}
for relative, markers in source_markers.items():
    source = (ROOT / relative).read_text(encoding="utf-8")
    for marker in markers:
        if marker not in source:
            fail(f"runtime_environment_path_semantics_missing:{relative}:{marker}")

dynamic_path_semantics()

for error in errors:
    print(f"[FAIL] {error}")
if errors:
    raise SystemExit(1)
print(f"[OK] runtime environment contract: {len(names)} declared variables, no production test bypass")
