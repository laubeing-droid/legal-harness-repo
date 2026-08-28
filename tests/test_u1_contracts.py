"""U1 unified contract set: manifest, external lock, breaking checker, boundaries."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(ROOT / script), *args], cwd=ROOT, capture_output=True, text=True
    )


class U1ContractSetTests(unittest.TestCase):
    def test_contract_set_manifest_is_deterministic_and_covers_contract_sources(self) -> None:
        manifest_path = ROOT / "rules/contracts/contract-set-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], "1.0")
        files = manifest["files"]
        self.assertEqual(files, sorted(files, key=lambda row: row["path"].encode("utf-8")))
        for row in files:
            source = ROOT / str(row["path"])
            self.assertTrue(source.is_file(), row["path"])
            raw = source.read_bytes()
            self.assertEqual(len(raw), row["bytes"], row["path"])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row["sha256"], row["path"])
        covered = {row["path"] for row in files}
        self.assertIn("rules/contracts/contract-catalog.json", covered)
        self.assertIn("rules/contracts/runtime/runtime-metadata.schema.json", covered)
        self.assertIn("rules/contracts/external-contract-lock.json", covered)
        self.assertIn("rules/role-contracts/case-conductor.json", covered)
        self.assertNotIn("rules/contracts/contract-set-manifest.json", covered)

    def test_new_contract_schemas_are_closed_with_explicit_version(self) -> None:
        roots = ["rules/contracts/runtime", "rules/contracts/adapters", "rules/contracts/behavior"]
        for root in roots:
            for path in sorted((ROOT / root).rglob("*.schema.json")):
                schema = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema", path.name)
                self.assertIs(schema.get("additionalProperties"), False, path.name)
                self.assertEqual(
                    schema.get("properties", {}).get("schema_version"), {"const": "1.0"}, path.name
                )
                self.assertIn("schema_version", schema.get("required", []), path.name)

    def test_sanitization_binding_schema_excludes_raw_surface(self) -> None:
        schema = json.loads((ROOT / "rules/contracts/sanitization-binding.schema.json").read_text(encoding="utf-8"))
        properties = set(schema["properties"])
        forbidden = {"raw_value", "mapping", "original_path", "original_filename", "forbidden_values"}
        self.assertFalse(properties & forbidden)
        self.assertEqual(schema["properties"]["scope"], {"const": "EXTERNAL_MODEL_INPUT"})

    def test_external_contract_lock_matches_exact_copies(self) -> None:
        result = _run("tools/verify/verify-external-contracts.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lock = json.loads((ROOT / "rules/contracts/external-contract-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["source_commit"], "3669b8a40b030f0b11479fd8cd67bf1b78f9e3be")
        for name in lock["files"]:
            source = ROOT / "rules/contracts/external/legal-anonymizer/schemas" / name
            self.assertTrue(source.is_file(), name)

    def test_external_schema_tamper_fails_lock_verification(self) -> None:
        target = ROOT / "rules/contracts/external/legal-anonymizer/schemas/sanitized-bundle-v1.schema.json"
        original = target.read_bytes()
        try:
            target.write_bytes(original.replace(b'"title"', b'"title "', 1))
            result = _run("tools/verify/verify-external-contracts.py")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("locked_schema_bytes_drift", result.stdout)
        finally:
            target.write_bytes(original)

    def test_trust_root_keys_are_examples_only(self) -> None:
        for path in sorted((ROOT / "rules/contracts/external/legal-anonymizer/public-keys").glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "EXAMPLE_ONLY_NOT_A_PRODUCTION_SIGNER")
            self.assertRegex(record["public_key_hex"], r"^[0-9a-f]{64}$")
            self.assertNotIn("private_key_hex", record)

    def test_breaking_checker_passes_on_additive_state_and_detects_narrowed_enum(self) -> None:
        baseline = (ROOT / "rules/contracts/breaking-baseline-ref.txt").read_text(encoding="utf-8").strip()
        self.assertTrue(baseline)
        ok = _run("tools/contracts/check_breaking.py")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        # negative: narrowing an enum on disk must fail against the same ref
        # (public-request.schema.json is a generated artifact; restoring bytes is safe)
        target = ROOT / "rules/contracts/public-request.schema.json"
        original = target.read_bytes()
        try:
            schema = json.loads(original.decode("utf-8"))
            schema["properties"]["work_mode"]["enum"] = schema["properties"]["work_mode"]["enum"][:-1]
            target.write_bytes(
                (json.dumps(schema, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            )
            bad = _run("tools/contracts/check_breaking.py")
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("enum_narrowed", bad.stdout)
        finally:
            target.write_bytes(original)

    def test_boundary_verifier_passes_and_detects_core_violation(self) -> None:
        ok = _run("tools/verify/verify-boundaries.py")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        boundaries = _load(ROOT / "tools/verify/verify-boundaries.py", "boundaries_module")
        errors: list[str] = []
        saved_core = boundaries.CORE_ROOT
        saved_src = boundaries.SRC_CORE_ROOT
        saved_root = boundaries.ROOT
        try:
            with tempfile.TemporaryDirectory() as temporary:
                fake_repo = Path(temporary)
                fake_core = fake_repo / "harness"
                fake_core.mkdir()
                (fake_core / "rogue.py").write_text("import os\nX = os.environ.get('WORKBUDDY_PLUGIN_ROOT')\n", encoding="utf-8")
                boundaries.CORE_ROOT = fake_core
                boundaries.SRC_CORE_ROOT = fake_repo / "absent-src"
                boundaries.ROOT = fake_repo
                boundaries.check_core(errors)
        finally:
            boundaries.CORE_ROOT = saved_core
            boundaries.SRC_CORE_ROOT = saved_src
            boundaries.ROOT = saved_root
        self.assertTrue(any("workbuddy_env_read" in error for error in errors))

    def test_generated_clean_two_runs_identical(self) -> None:
        result = _run("tools/contracts/check_generated_clean.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_legacy_workbuddy_allowlist_is_minimal(self) -> None:
        boundaries = _load(ROOT / "tools/verify/verify-boundaries.py", "boundaries_module2")
        self.assertEqual(boundaries.LEGACY_WORKBUDDY_ALLOWLIST, {"host_adapter.py", "public_entry.py"})


if __name__ == "__main__":
    unittest.main()
