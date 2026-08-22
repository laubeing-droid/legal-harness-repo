from __future__ import annotations

import importlib.util
import os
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


class RuntimeEnvironmentPathTests(unittest.TestCase):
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
