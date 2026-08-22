from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_ROOT = ROOT / "tools/workflow-tools"
sys.path.insert(0, str(WORKFLOW_ROOT))

from automation_retirement_guard import (  # noqa: E402
    AutomationRetirementRejected,
    enforce_retirement,
)
from harness.host_adapter import HostAdapterUnavailable, load_protected_key  # noqa: E402
from harness.public_entry import local_knowledge_provider, material_root, state_root  # noqa: E402
from harness.word_template import WordTemplateError, template_root_from_env  # noqa: E402

WRAPPER_PATH = ROOT / "skills/legal-harness/run_harness.py"
SPEC = importlib.util.spec_from_file_location("legal_harness_runtime_wrapper", WRAPPER_PATH)
assert SPEC and SPEC.loader
runtime_wrapper = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = runtime_wrapper
SPEC.loader.exec_module(runtime_wrapper)

DOCTOR_PATH = ROOT / "tools/verify/doctor.py"
DOCTOR_SPEC = importlib.util.spec_from_file_location("legal_harness_doctor", DOCTOR_PATH)
assert DOCTOR_SPEC and DOCTOR_SPEC.loader
doctor = importlib.util.module_from_spec(DOCTOR_SPEC)
sys.modules[DOCTOR_SPEC.name] = doctor
DOCTOR_SPEC.loader.exec_module(doctor)


class RuntimeEnvironmentPathTests(unittest.TestCase):
    def test_lock_requires_exact_versions_and_ignores_unrelated_packages(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "requirements.lock"
            lock.write_text(
                "Alpha_Pkg==1.2.3 \\\n    --hash=sha256:" + "0" * 64 + "\nsecond.pkg==4.5.6\n",
                encoding="utf-8",
            )
            pins = doctor.parse_lock(lock)
        self.assertEqual(pins, {"alpha-pkg": "1.2.3", "second-pkg": "4.5.6"})
        self.assertEqual(
            doctor.locked_dependency_failures(
                pins, {"alpha-pkg": "1.2.0", "unrelated": "99"}
            ),
            ["dependency version drift: alpha-pkg locked=1.2.3 installed=1.2.0", "missing dependency: second-pkg==4.5.6"],
        )
        self.assertEqual(
            doctor.locked_dependency_failures(
                pins, {"alpha-pkg": "1.2.3", "second-pkg": "4.5.6", "unrelated": "99"}
            ),
            [],
        )

    def test_lock_rejects_duplicate_and_non_exact_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "requirements.lock"
            lock.write_text("one>=1\none==1\none==1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non_exact_lock_entry"):
                doctor.parse_lock(lock)
            lock.write_text("one==1\nONE==1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate_lock_entry:one"):
                doctor.parse_lock(lock)

    def test_development_gate_rejects_retired_command_and_broken_link(self) -> None:
        gate_path = ROOT / "tools/verify/verify-development-gates.py"
        spec = importlib.util.spec_from_file_location("legal_harness_development_gate", gate_path)
        assert spec and spec.loader
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            (root / "skills/system").mkdir(parents=True)
            (root / "plugin.json").write_text(json.dumps({
                "version": "2026.8.22", "commands": ["legal-harness"],
                "agents": ["a", "b", "c", "d", "e"],
            }), encoding="utf-8")
            (root / "docs/USER-MANUAL.md").write_text(
                "> 版本：old\n1 Command / 5 Agents / 0 Skills\n"
                "`/legal-harness:legal-harness` -> loopguard\n[missing](missing.md)\n",
                encoding="utf-8",
            )
            (root / "skills/system/README.md").write_text("internal", encoding="utf-8")
            failures = gate.document_contract_errors(root)
        self.assertIn("retired_loopguard_documented", failures)
        self.assertTrue(any(item.startswith("broken_markdown_link:") for item in failures))

    def test_user_manual_matches_manifest_surface_and_local_links(self) -> None:
        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        manual_path = ROOT / "docs/USER-MANUAL.md"
        manual = manual_path.read_text(encoding="utf-8")
        system_readme = (ROOT / "skills/system/README.md").read_text(encoding="utf-8")
        self.assertIn(f"> 版本：{manifest['version']}", manual)
        self.assertIn("1 Command / 5 Agents / 0 Skills", manual)
        self.assertEqual(manifest["commands"], ["legal-harness"])
        self.assertEqual(len(manifest["agents"]), 5)
        self.assertIn("/legal-harness:legal-harness", manual)
        self.assertNotIn("loopguard", manual)
        self.assertNotIn("loopguard", system_readme)
        for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", manual):
            if "://" not in target and not target.startswith("#"):
                self.assertTrue((manual_path.parent / target.split("#", 1)[0]).is_file(), target)

    def test_public_state_and_protected_keys_enforce_absolute_separated_paths(self) -> None:
        with patch.dict(os.environ, {"LH_LEGAL_STATE_ROOT": "relative/state"}, clear=False):
            with self.assertRaisesRegex(ValueError, "absolute"):
                state_root()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / "state"
            credentials = state / "credentials"
            credentials.mkdir(parents=True)
            key = credentials / "host.key"
            key.write_bytes(b"k" * 32)
            outside = root / "outside.key"
            outside.write_bytes(b"o" * 32)
            with patch.dict(os.environ, {
                "LH_LEGAL_STATE_ROOT": str(state), "LH_HOST_BROKER_VERIFY_KEY": "relative/key",
            }, clear=False):
                with self.assertRaisesRegex(HostAdapterUnavailable, "absolute"):
                    load_protected_key("LH_HOST_BROKER_VERIFY_KEY")
            with patch.dict(os.environ, {
                "LH_LEGAL_STATE_ROOT": str(state), "LH_HOST_BROKER_VERIFY_KEY": str(outside),
            }, clear=False):
                with self.assertRaisesRegex(HostAdapterUnavailable, "protected_credentials"):
                    load_protected_key("LH_HOST_BROKER_VERIFY_KEY")
            with patch.dict(os.environ, {
                "LH_LEGAL_STATE_ROOT": str(state), "LH_HOST_BROKER_VERIFY_KEY": str(key),
            }, clear=False):
                self.assertEqual(load_protected_key("LH_HOST_BROKER_VERIFY_KEY"), b"k" * 32)

    def test_public_material_root_is_optional_and_absolute(self) -> None:
        with patch.dict(os.environ, {"LH_LEGAL_MATERIAL_ROOT": "relative/materials"}, clear=False):
            with self.assertRaisesRegex(ValueError, "absolute"):
                material_root()
        with tempfile.TemporaryDirectory() as temporary:
            expected = Path(temporary).resolve()
            with patch.dict(os.environ, {"LH_LEGAL_MATERIAL_ROOT": str(expected)}, clear=False):
                self.assertEqual(material_root(), expected)

    def test_local_knowledge_provider_paths_are_paired_and_absolute(self) -> None:
        with patch.dict(os.environ, {
            "LH_KNOWLEDGE_PROVIDER_ROOT": "",
            "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY": "",
        }, clear=False):
            self.assertIsNone(local_knowledge_provider())
        with patch.dict(os.environ, {
            "LH_KNOWLEDGE_PROVIDER_ROOT": "relative/provider",
            "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY": "relative/key",
        }, clear=False):
            with self.assertRaisesRegex(ValueError, "absolute"):
                local_knowledge_provider()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            key = root / "verify.key"
            key.write_bytes(b"k" * 32)
            with patch.dict(os.environ, {
                "LH_KNOWLEDGE_PROVIDER_ROOT": str(root),
                "LH_KNOWLEDGE_PROVIDER_VERIFY_KEY": str(key),
            }, clear=False):
                provider = local_knowledge_provider()
                self.assertIsNotNone(provider)
                self.assertEqual(provider.root, root.resolve())

    def test_plugin_root_rejects_relative_file_symlink_and_state_overlap(self) -> None:
        with patch.dict(os.environ, {"WORKBUDDY_PLUGIN_ROOT": "relative/plugin"}, clear=False):
            with self.assertRaisesRegex(runtime_wrapper.RuntimePathError, "absolute"):
                runtime_wrapper.plugin_root()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            file_path = root / "plugin-file"
            file_path.write_text("not a directory", encoding="utf-8")
            with patch.dict(
                os.environ, {"WORKBUDDY_PLUGIN_ROOT": str(file_path)}, clear=False,
            ):
                with self.assertRaisesRegex(runtime_wrapper.RuntimePathError, "directory"):
                    runtime_wrapper.plugin_root()

            plugin = root / "legal-harness"
            plugin.mkdir()
            with patch.dict(
                os.environ,
                {
                    "WORKBUDDY_PLUGIN_ROOT": str(plugin),
                    "LH_LEGAL_STATE_ROOT": str(plugin / "state"),
                },
                clear=False,
            ):
                with self.assertRaisesRegex(runtime_wrapper.RuntimePathError, "physically_separate"):
                    runtime_wrapper.plugin_root()

            with patch.dict(
                os.environ, {"WORKBUDDY_PLUGIN_ROOT": str(plugin)}, clear=False,
            ), patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaisesRegex(runtime_wrapper.RuntimePathError, "symlink"):
                    runtime_wrapper.plugin_root()

    def test_template_root_rejects_relative_file_and_symlink(self) -> None:
        with patch.dict(os.environ, {"LH_WORD_TEMPLATE_ROOT": "relative/templates"}, clear=False):
            with self.assertRaisesRegex(WordTemplateError, "absolute_required"):
                template_root_from_env()

        with tempfile.TemporaryDirectory() as temporary:
            file_path = Path(temporary) / "template-file"
            file_path.write_text("not a directory", encoding="utf-8")
            with patch.dict(
                os.environ, {"LH_WORD_TEMPLATE_ROOT": str(file_path)}, clear=False,
            ):
                with self.assertRaisesRegex(WordTemplateError, "directory_required"):
                    template_root_from_env()

            with patch.dict(
                os.environ, {"LH_WORD_TEMPLATE_ROOT": str(Path(temporary))}, clear=False,
            ), patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaisesRegex(WordTemplateError, "symlink_forbidden"):
                    template_root_from_env()

    def test_automation_policy_and_database_reject_relative_and_wrong_type(self) -> None:
        with patch.dict(
            os.environ,
            {
                "LH_AUTOMATION_RETIREMENT_POLICY": "relative/policy.json",
                "LH_WORKBUDDY_DB": "relative/workbuddy.db",
            },
            clear=False,
        ):
            with self.assertRaisesRegex(AutomationRetirementRejected, "not_absolute"):
                enforce_retirement()

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with patch.dict(
                os.environ,
                {
                    "LH_AUTOMATION_RETIREMENT_POLICY": str(directory),
                    "LH_WORKBUDDY_DB": str(directory),
                },
                clear=False,
            ):
                with self.assertRaisesRegex(AutomationRetirementRejected, "file_invalid"):
                    enforce_retirement()

            policy = directory / "policy.json"
            database = directory / "workbuddy.db"
            policy.write_text("{}", encoding="utf-8")
            database.write_bytes(b"not-used")
            with patch.dict(
                os.environ,
                {
                    "LH_AUTOMATION_RETIREMENT_POLICY": str(policy),
                    "LH_WORKBUDDY_DB": str(database),
                },
                clear=False,
            ), patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaisesRegex(AutomationRetirementRejected, "symlink_forbidden"):
                    enforce_retirement()


if __name__ == "__main__":
    unittest.main()
