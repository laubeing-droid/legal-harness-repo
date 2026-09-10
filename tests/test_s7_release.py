"""S7 release tests: deterministic plain packaging and exact allowlist coherence.

SPLIT-LOCAL-3: no signing envelope, no installer ledger, no repository commit
broker. What must still hold: byte-identical rebuilds from one commit, exact
allowlist selection, canonical archive metadata, sha256 inventory coherence
and Windows-safe package paths.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/release"))

from production_release import (  # noqa: E402
    ReleaseError,
    _dependencies,
    _selected,
    _tree_entries,
    _validate_package_path,
    build,
    canonical,
    sha256,
    verify,
)


def run(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return result.stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text, encoding="utf-8", newline="")


class S7ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"; self.repo.mkdir()
        run(self.repo, "init", "-b", "main"); run(self.repo, "config", "user.email", "test@example.invalid"); run(self.repo, "config", "user.name", "Test")
        self.policy = {
            "schema_version": "1.0",
            "exact_files": [
                ".codebuddy-plugin/marketplace.json", ".codebuddy-plugin/plugin.json", "LICENSE", "NOTICE",
                "install.ps1", "plugin.json", "requirements.lock", "rules/package-allowlist.json",
                "rules/runtime-environment.json", "uninstall.ps1",
            ],
            "prefixes": [],
            "forbidden_prefixes": ["tests/", ".git/"],
        }
        for path in self.policy["exact_files"]:
            if path == "rules/package-allowlist.json":
                continue
            write(self.repo / path, "{}\n" if path.endswith(".json") else "fixture\n")
        write(self.repo / "rules/package-allowlist.json", json.dumps(self.policy))
        write(
            self.repo / "requirements.lock",
            "cffi==2.1.1 \\\n"
            f"    --hash=sha256:{'1' * 64}\n"
            "cryptography==50.0.0 \\\n"
            f"    --hash=sha256:{'2' * 64}\n",
        )
        run(self.repo, "add", "-A"); run(self.repo, "commit", "-m", "fixture")
        self.commit = run(self.repo, "rev-parse", "HEAD")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def build_release(self, name: str, epoch: int = 2):
        return build(self.repo, self.commit, self.root / name, epoch)

    def commit_changes(self, message: str) -> None:
        run(self.repo, "add", "-A"); run(self.repo, "commit", "-m", message)
        self.commit = run(self.repo, "rev-parse", "HEAD")

    def test_target_workbuddy_marketplace_contract(self) -> None:
        plugin = json.loads((ROOT / ".codebuddy-plugin/plugin.json").read_bytes())
        marketplace = json.loads((ROOT / ".codebuddy-plugin/marketplace.json").read_bytes())
        self.assertEqual(
            marketplace["plugins"],
            [{
                "name": plugin["name"],
                "description": plugin["description"],
                "source": "./",
                "version": plugin["version"],
            }],
        )
        self.assertNotIn("schemaVersion", plugin)
        self.assertNotIn("schemaVersion", marketplace)
        self.assertNotIn("protocol_status", marketplace)

    def test_two_clean_builds_are_byte_identical_and_source_is_bound(self) -> None:
        first = self.build_release("first"); second = self.build_release("second")
        self.assertEqual(first.package.read_bytes(), second.package.read_bytes())
        receipt = verify(first.package)
        self.assertEqual(receipt["source_commit"], self.commit)
        self.assertEqual(receipt["source_tree"], run(self.repo, "rev-parse", "HEAD^{tree}"))
        self.assertNotIn(b"source_commit\":\"unknown", first.package.read_bytes())
        with zipfile.ZipFile(first.package) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read("BUILD-MANIFEST.json"))
            sums = json.loads(archive.read("SHA256SUMS.json"))["files"]
        self.assertEqual(set(names), {row["path"] for row in sums} | {"SHA256SUMS.json"})
        self.assertEqual({row["path"] for row in manifest["files"]}, set(self.policy["exact_files"]))
        for row in manifest["files"]:
            raw = zipfile.ZipFile(first.package).read(row["path"])
            self.assertEqual((len(raw), sha256(raw)), (row["bytes"], row["sha256"]))

    def test_s0_tracked_digest_uses_index_blob_not_checkout_line_endings(self) -> None:
        repo = self.root / "s0-eol-repo"
        repo.mkdir()
        run(repo, "init", "-b", "main")
        run(repo, "config", "core.autocrlf", "true")
        source = repo / "sample.txt"
        source.write_bytes(b"alpha\r\n")
        run(repo, "add", "sample.txt")
        blob = subprocess.check_output(["git", "-C", str(repo), "show", ":sample.txt"])
        self.assertEqual(blob, b"alpha\n")
        self.assertEqual(source.read_bytes(), b"alpha\r\n")

    def test_builder_ignores_git_replace_objects(self) -> None:
        original_commit = self.commit
        original_tree = run(self.repo, "rev-parse", "HEAD^{tree}")
        write(self.repo / "install.ps1", "replacement tree content\n")
        self.commit_changes("replacement commit")
        run(self.repo, "replace", original_commit, self.commit)
        release = build(self.repo, original_commit, self.root / "replace-object-build", 2)
        receipt = verify(release.package)
        self.assertEqual(receipt["source_commit"], original_commit)
        self.assertEqual(receipt["source_tree"], original_tree)
        with zipfile.ZipFile(release.package) as archive:
            self.assertEqual(archive.read("install.ps1"), b"fixture\n")

    def test_builder_fixed_commit_ignores_inherited_git_environment(self) -> None:
        expected_commit = self.commit
        expected_tree = run(self.repo, "rev-parse", "HEAD^{tree}")
        attacker = self.root / "attacker-repo"
        attacker.mkdir()
        run(attacker, "init", "-b", "main")
        run(attacker, "config", "user.email", "attacker@example.invalid")
        run(attacker, "config", "user.name", "Attacker")
        write(attacker / "install.ps1", "attacker tree content\n")
        run(attacker, "add", "install.ps1")
        run(attacker, "commit", "-m", "attacker fixture")
        attacker_commit = run(attacker, "rev-parse", "HEAD")
        hostile_config = self.root / "hostile.gitconfig"
        write(hostile_config, "[core]\n\thooksPath = hostile-hooks\n")
        poisoned_environment = {
            "GIT_DIR": str((attacker / ".git").resolve()),
            "GIT_WORK_TREE": str(attacker.resolve()),
            "GIT_OBJECT_DIRECTORY": str((attacker / ".git/objects").resolve()),
            "GIT_CONFIG_GLOBAL": str(hostile_config.resolve()),
            "GIT_CONFIG_SYSTEM": str(hostile_config.resolve()),
            "GIT_REPLACE_REF_BASE": "refs/hostile-replacements/",
        }
        with patch.dict(os.environ, poisoned_environment):
            self.assertEqual(run(self.repo, "rev-parse", "HEAD"), attacker_commit)
            release = build(self.repo, expected_commit, self.root / "poisoned-environment-build", 2)
        receipt = verify(release.package)
        self.assertEqual(receipt["source_commit"], expected_commit)
        self.assertEqual(receipt["source_tree"], expected_tree)
        with zipfile.ZipFile(release.package) as archive:
            self.assertEqual(archive.read("install.ps1"), b"fixture\n")

    def test_allowlist_is_exact_only_and_suffix_files_do_not_land(self) -> None:
        policy = dict(self.policy); policy["prefixes"] = ["rules/"]
        write(self.repo / "rules/package-allowlist.json", json.dumps(policy)); self.commit_changes("bad prefix")
        with self.assertRaisesRegex(ReleaseError, "exact-only"):
            self.build_release("bad-prefix")

        policy["prefixes"] = []
        write(self.repo / "rules/package-allowlist.json", json.dumps(policy))
        write(self.repo / "rules/runtime-environment.json.bak", "must not land\n")
        self.commit_changes("unselected suffix")
        release = self.build_release("suffix")
        with zipfile.ZipFile(release.package) as archive:
            self.assertNotIn("rules/runtime-environment.json.bak", archive.namelist())

        generated_alias_policy = {
            "schema_version": "1.0", "exact_files": ["sha256sums.json"],
            "prefixes": [], "forbidden_prefixes": [],
        }
        with self.assertRaisesRegex(ReleaseError, "generated package member"):
            _selected({"sha256sums.json": ("100644", "blob")}, generated_alias_policy)

        write(self.repo / "manuals/unlisted.md", "# Unlisted\n\nbody\n")
        self.commit_changes("unlisted manual")
        with self.assertRaisesRegex(ReleaseError, "tracked manuals and package allowlist differ"):
            self.build_release("unlisted-manual")

    def test_repository_allowlist_matches_tracked_tree(self) -> None:
        policy = json.loads((ROOT / "rules/package-allowlist.json").read_bytes())
        # Compare against the INDEX (the tree being committed). On a clean
        # checkout the index equals HEAD, so the guarantee is identical; an
        # atomic commit that adds packaged files together with their
        # allowlist entries would otherwise be unsatisfiable at pre-commit
        # time, when HEAD necessarily lags the staged tree.
        raw = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z"],
            check=True, capture_output=True,
        ).stdout
        entries = {
            path.decode("utf-8"): ("100644", "blob")
            for path in raw.split(b"\0") if path
        }
        selected = _selected(entries, policy)
        self.assertEqual(selected, sorted(policy["exact_files"]))
        for path in selected:
            self.assertTrue((ROOT / path).is_file(), path)

    def test_nul_tree_parser_preserves_newline_and_selected_mode_is_rejected(self) -> None:
        record = b"100644 blob " + b"0" * 40 + b"\trules/line\nbreak.txt\0"
        with patch("production_release.git", return_value=record):
            entries = _tree_entries(Path("."), "0" * 40)
        self.assertIn("rules/line\nbreak.txt", entries)
        policy = {"schema_version": "1.0", "exact_files": ["install.ps1"], "prefixes": [], "forbidden_prefixes": []}
        with self.assertRaisesRegex(ReleaseError, "unsupported Git object mode"):
            _selected({"install.ps1": ("100755", "blob")}, policy)

    def test_windows_unsafe_package_paths_are_rejected(self) -> None:
        unsafe = (
            "C" + ":/outside.txt", "C" + ":outside.txt", "inside.txt:stream",
            "nested/CON.txt", "nested/trailing.", "nested/trailing ",
            "nested/question?.txt", "nested/control\x01.txt",
        )
        for path in unsafe:
            with self.subTest(path=path):
                with self.assertRaisesRegex(ReleaseError, "Windows-safe"):
                    _validate_package_path(path)

    def test_lock_requires_exact_pins_unique_projects_and_sha256_hashes(self) -> None:
        with self.assertRaisesRegex(ReleaseError, "hashes missing"):
            _dependencies(b"cryptography==50.0.0\n")
        with self.assertRaisesRegex(ReleaseError, "non-hash option"):
            _dependencies(b"cryptography==50.0.0 --index-url=https://example.invalid\n")
        duplicate = (
            f"typing_extensions==4.16.0 --hash=sha256:{'3' * 64}\n"
            f"typing-extensions==4.16.0 --hash=sha256:{'4' * 64}\n"
        ).encode()
        with self.assertRaisesRegex(ReleaseError, "duplicate requirements.lock project"):
            _dependencies(duplicate)
        locked = {row["name"]: row["version"] for row in _dependencies((ROOT / "requirements.lock").read_bytes())}
        self.assertEqual(locked.get("tzdata"), "2026.3")

    def test_archive_manifest_sums_and_member_sets_must_be_identical(self) -> None:
        from production_release import _zip

        release = self.build_release("extra-member")
        with zipfile.ZipFile(release.package) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        files["zz-unexpected.txt"] = b"not in sums"
        replacement = release.package.with_name("replacement.zip")
        _zip(files, replacement, 2)
        release.package.unlink(); replacement.replace(release.package)
        with self.assertRaisesRegex(ReleaseError, "member set does not match SHA256SUMS"):
            verify(release.package)

        release = self.build_release("bad-manifest")
        with zipfile.ZipFile(release.package) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files["BUILD-MANIFEST.json"]); manifest["files"] = manifest["files"][:-1]
        files["BUILD-MANIFEST.json"] = canonical(manifest)
        sum_rows = [{"path": path, "sha256": sha256(raw)} for path, raw in sorted(files.items()) if path != "SHA256SUMS.json"]
        files["SHA256SUMS.json"] = canonical({"schema_version": "1.0", "files": sum_rows})
        replacement = release.package.with_name("replacement2.zip")
        _zip(files, replacement, 2)
        release.package.unlink(); replacement.replace(release.package)
        with self.assertRaisesRegex(ReleaseError, "manifest source file set mismatch"):
            verify(release.package)

    def test_build_refuses_output_inside_repository_and_overwrite(self) -> None:
        with self.assertRaisesRegex(ReleaseError, "outside source repository"):
            build(self.repo, self.commit, self.repo / "nested-output", 2)
        release = self.build_release("once")
        (self.root / "once").exists()
        with self.assertRaisesRegex(ReleaseError, "non-empty output directory"):
            build(self.repo, self.commit, self.root / "once", 2)


if __name__ == "__main__":
    unittest.main()
