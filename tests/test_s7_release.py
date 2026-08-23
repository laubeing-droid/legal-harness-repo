from __future__ import annotations

import hashlib
import base64
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/release"))
sys.path.insert(0, str(ROOT / "tools/inventory"))

from build_s0_fact_freeze import build_inventory  # noqa: E402
from installer_service import (  # noqa: E402
    InstallationError, _safe_extract, initialize_ledger, install, seal_authorization, uninstall,
)
from production_release import (  # noqa: E402
    ReleaseError,
    _dependencies,
    _selected,
    _tree_entries,
    _validate_package_path,
    _zip,
    build,
    canonical,
    release_key_id,
    sha256,
    verify,
)
from repository_commit_broker import (  # noqa: E402
    CommitBrokerError, _canonical_repo_path, commit, commit_authorization_subject,
    initialize_commit_ledger, seal_authorization as seal_commit_authorization,
    staged_manifest,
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
                "rules/production-gates.yaml", "uninstall.ps1",
            ],
            "prefixes": [],
            "forbidden_prefixes": ["tests/", ".git/"],
        }
        write(self.repo / "rules/production-gates.yaml", "releaseable: false\n")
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
        self.private = Ed25519PrivateKey.generate()
        self.private_path = self.root / "release-private.pem"; self.public_path = self.root / "release-public.pem"
        self.private_path.write_bytes(self.private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.public_path.write_bytes(self.private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.release_key_id = release_key_id(self.private.public_key())

    def tearDown(self) -> None:
        self.temp.cleanup()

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

    def build_release(self, name: str, epoch: int = 2, previous: str = "0" * 64):
        return build(self.repo, self.commit, self.root / name, self.private_path, self.release_key_id, epoch, previous)

    def commit_changes(self, message: str) -> None:
        run(self.repo, "add", "-A"); run(self.repo, "commit", "-m", message)
        self.commit = run(self.repo, "rev-parse", "HEAD")

    def replace_package_and_resign(self, release, files: dict[str, bytes], epoch: int = 2) -> None:
        replacement = release.package.with_name("replacement.zip")
        _zip(files, replacement, epoch)
        release.package.unlink(); replacement.replace(release.package)
        envelope = json.loads(release.envelope.read_bytes())
        envelope.pop("signature")
        envelope["package_sha256"] = sha256(release.package.read_bytes())
        signature = base64.b64encode(self.private.sign(canonical(envelope))).decode("ascii")
        release.envelope.write_bytes(canonical({**envelope, "signature": signature}))

    def authorization(self, operation: str, subject: str, nonce: str, allowed_paths: list[str]) -> dict[str, object]:
        now = datetime.now(timezone.utc)
        return {"schema_version": "1.0", "authorization_id": f"auth-{nonce}", "authorization_kind": "installation", "subject_ref": subject,
                "user_message_hash": "a" * 64,
                "nonce": nonce, "issued_at": (now - timedelta(minutes=1)).isoformat(), "expires_at": (now + timedelta(minutes=5)).isoformat(),
                "single_use": True, "allowed_paths": allowed_paths, "allowed_operations": [operation],
                "revoked_at": "unknown", "status": "ISSUED"}

    def implementation_authorization(
        self, sealed: dict[str, object], nonce: str, allowed_paths: list[str], ledger: Path,
    ) -> dict[str, object]:
        now = datetime.now(timezone.utc)
        return {
            "schema_version": "1.0", "authorization_id": f"implementation-{nonce}",
            "authorization_kind": "implementation",
            "subject_ref": commit_authorization_subject(self.repo, sealed, ledger),
            "user_message_hash": "b" * 64, "nonce": nonce,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(minutes=5)).isoformat(), "single_use": True,
            "allowed_paths": allowed_paths, "allowed_operations": ["commit"],
            "revoked_at": "unknown", "status": "ISSUED",
        }

    def test_two_clean_builds_are_byte_identical_and_source_is_bound(self) -> None:
        first = self.build_release("first"); second = self.build_release("second")
        self.assertEqual(first.package.read_bytes(), second.package.read_bytes())
        self.assertEqual(first.envelope.read_bytes(), second.envelope.read_bytes())
        receipt = verify(first.envelope, self.public_path)
        self.assertEqual(receipt["source_commit"], self.commit)
        self.assertEqual((receipt["minimum_state_schema"], receipt["maximum_state_schema"]), (6, 6))
        self.assertNotIn(b"source_commit\":\"unknown", first.package.read_bytes())
        with zipfile.ZipFile(first.package) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read("BUILD-MANIFEST.json"))
            sums = json.loads(archive.read("SHA256SUMS.json"))["files"]
            sbom = json.loads(archive.read("SBOM.cdx.json"))
        self.assertEqual(set(names), {row["path"] for row in sums} | {"SHA256SUMS.json"})
        self.assertEqual({row["path"] for row in manifest["files"]}, set(self.policy["exact_files"]))
        self.assertEqual([row["name"] for row in sbom["components"]], ["cffi", "cryptography"])
        self.assertTrue(all(row["hashes"] for row in sbom["components"]))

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

        row = next(item for item in build_inventory(repo) if item["path"] == "sample.txt")
        self.assertEqual(row["bytes"], len(blob))
        self.assertEqual(row["sha256"], hashlib.sha256(blob).hexdigest())

    def test_builder_ignores_git_replace_objects(self) -> None:
        original_commit = self.commit
        original_tree = run(self.repo, "rev-parse", "HEAD^{tree}")
        write(self.repo / "install.ps1", "replacement tree content\n")
        self.commit_changes("replacement commit")
        run(self.repo, "replace", original_commit, self.commit)
        release = build(
            self.repo, original_commit, self.root / "replace-object-build",
            self.private_path, self.release_key_id, 2, "0" * 64,
        )
        receipt = verify(release.envelope, self.public_path)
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
            release = build(
                self.repo, expected_commit, self.root / "poisoned-environment-build",
                self.private_path, self.release_key_id, 2, "0" * 64,
            )
        receipt = verify(release.envelope, self.public_path)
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
        write(self.repo / "rules/production-gates.yaml.bak", "must not land\n")
        self.commit_changes("unselected suffix")
        release = self.build_release("suffix")
        with zipfile.ZipFile(release.package) as archive:
            self.assertNotIn("rules/production-gates.yaml.bak", archive.namelist())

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

    def test_nul_tree_parser_preserves_newline_and_selected_mode_is_rejected(self) -> None:
        record = b"100644 blob " + b"0" * 40 + b"\trules/line\nbreak.txt\0"
        with patch("production_release.git", return_value=record):
            entries = _tree_entries(Path("."), "0" * 40)
        self.assertIn("rules/line\nbreak.txt", entries)
        policy = {"schema_version": "1.0", "exact_files": ["install.ps1"], "prefixes": [], "forbidden_prefixes": []}
        with self.assertRaisesRegex(ReleaseError, "unsupported Git object mode"):
            _selected({"install.ps1": ("100755", "blob")}, policy)

    def test_windows_unsafe_package_and_commit_paths_are_rejected(self) -> None:
        unsafe = (
            "C" + ":/outside.txt", "C" + ":outside.txt", "inside.txt:stream",
            "nested/CON.txt", "nested/trailing.", "nested/trailing ",
            "nested/question?.txt", "nested/control\x01.txt",
        )
        for path in unsafe:
            with self.subTest(path=path, validator="package"):
                with self.assertRaisesRegex(ReleaseError, "Windows-safe"):
                    _validate_package_path(path)
            with self.subTest(path=path, validator="commit"):
                with self.assertRaisesRegex(CommitBrokerError, "Windows-safe"):
                    _canonical_repo_path(path)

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
        release = self.build_release("extra-member")
        with zipfile.ZipFile(release.package) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        files["zz-unexpected.txt"] = b"not in sums"
        self.replace_package_and_resign(release, files)
        with self.assertRaisesRegex(ReleaseError, "member set does not match SHA256SUMS"):
            verify(release.envelope, self.public_path)

        release = self.build_release("bad-manifest")
        with zipfile.ZipFile(release.package) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files["BUILD-MANIFEST.json"]); manifest["files"] = manifest["files"][:-1]
        files["BUILD-MANIFEST.json"] = canonical(manifest)
        sum_rows = [{"path": path, "sha256": sha256(raw)} for path, raw in sorted(files.items()) if path != "SHA256SUMS.json"]
        files["SHA256SUMS.json"] = canonical({"schema_version": "1.0", "files": sum_rows})
        self.replace_package_and_resign(release, files)
        with self.assertRaisesRegex(ReleaseError, "manifest source file set mismatch"):
            verify(release.envelope, self.public_path)

    def test_signature_package_tamper_revocation_and_private_key_location(self) -> None:
        result = self.build_release("release")
        with self.assertRaises(ReleaseError):
            verify(result.envelope, self.public_path, {self.release_key_id})
        alias = self.build_release("revoked-key-alias")
        envelope = json.loads(alias.envelope.read_bytes())
        envelope["key_id"] = "ed25519-" + "0" * 64
        unsigned = {key: value for key, value in envelope.items() if key != "signature"}
        envelope["signature"] = base64.b64encode(self.private.sign(canonical(unsigned))).decode("ascii")
        alias.envelope.write_bytes(canonical(envelope))
        with self.assertRaisesRegex(ReleaseError, "key identity"):
            verify(alias.envelope, self.public_path, {self.release_key_id})
        package = result.package; raw = package.read_bytes(); package.write_bytes(raw + b"tamper")
        with self.assertRaisesRegex(ReleaseError, "digest mismatch"):
            verify(result.envelope, self.public_path)
        inside_key = self.repo / "inside.pem"; inside_key.write_bytes(self.private_path.read_bytes())
        with self.assertRaisesRegex(ReleaseError, "outside source"):
            build(self.repo, self.commit, self.root / "bad", inside_key, self.release_key_id, 2, "0" * 64)

    def test_release_envelope_contract_and_state_schema_are_closed(self) -> None:
        release = self.build_release("bad-envelope-extra")
        envelope = json.loads(release.envelope.read_bytes())
        envelope["unexpected"] = True
        unsigned = {key: value for key, value in envelope.items() if key != "signature"}
        envelope["signature"] = base64.b64encode(self.private.sign(canonical(unsigned))).decode("ascii")
        release.envelope.write_bytes(canonical(envelope))
        with self.assertRaisesRegex(ReleaseError, "contract is not closed"):
            verify(release.envelope, self.public_path)

        release = self.build_release("bad-envelope-state")
        envelope = json.loads(release.envelope.read_bytes())
        envelope["minimum_state_schema"] = 4
        envelope["maximum_state_schema"] = 4
        unsigned = {key: value for key, value in envelope.items() if key != "signature"}
        envelope["signature"] = base64.b64encode(self.private.sign(canonical(unsigned))).decode("ascii")
        release.envelope.write_bytes(canonical(envelope))
        with self.assertRaisesRegex(ReleaseError, "values are invalid"):
            verify(release.envelope, self.public_path)

    def test_release_envelope_is_canonical_and_gate_registry_hash_is_bound(self) -> None:
        release = self.build_release("noncanonical-envelope")
        envelope = json.loads(release.envelope.read_bytes())
        release.envelope.write_text(json.dumps(envelope, indent=2), encoding="utf-8")
        with self.assertRaisesRegex(ReleaseError, "canonical"):
            verify(release.envelope, self.public_path)

        release = self.build_release("duplicate-envelope-field")
        raw = release.envelope.read_bytes()
        release.envelope.write_bytes(b'{"schema_version":"1.0",' + raw[1:])
        with self.assertRaisesRegex(ReleaseError, "duplicate"):
            verify(release.envelope, self.public_path)

        release = self.build_release("nonfinite-envelope-value")
        raw = release.envelope.read_bytes()
        release.envelope.write_bytes(raw.replace(b'"release_epoch":2', b'"release_epoch":NaN'))
        with self.assertRaisesRegex(ReleaseError, "constant"):
            verify(release.envelope, self.public_path)

        release = self.build_release("bad-gate-registry-hash")
        envelope = json.loads(release.envelope.read_bytes())
        envelope["gate_registry_sha256"] = "f" * 64
        unsigned = {key: value for key, value in envelope.items() if key != "signature"}
        envelope["signature"] = base64.b64encode(self.private.sign(canonical(unsigned))).decode("ascii")
        release.envelope.write_bytes(canonical(envelope))
        with self.assertRaisesRegex(ReleaseError, "gate registry digest mismatch"):
            verify(release.envelope, self.public_path)

    def test_signed_install_replay_downgrade_and_state_preserving_uninstall(self) -> None:
        release = self.build_release("epoch-2", 2); host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"; ledger = self.root / "state/install-ledger.json"
        install_paths = [str(target.resolve()), str(ledger.resolve())]
        auth = self.authorization("install", release.package_sha256, "nonce_install_0000000001", install_paths)
        initialize_ledger(target, ledger, host_key)
        receipt = install(release.envelope, self.public_path, target, ledger, auth, seal_authorization(auth, host_key), host_key)
        self.assertEqual(receipt["status"], "INSTALLED"); self.assertTrue(target.is_dir())
        with self.assertRaisesRegex(InstallationError, "replay"):
            install(release.envelope, self.public_path, target, ledger, auth, seal_authorization(auth, host_key), host_key)
        old = self.build_release("epoch-1", 1)
        old_auth = self.authorization("install", old.package_sha256, "nonce_install_0000000002", install_paths)
        with self.assertRaisesRegex(InstallationError, "downgrade"):
            install(old.envelope, self.public_path, target, ledger, old_auth, seal_authorization(old_auth, host_key), host_key)
        state = self.root / "persistent-state"; state.mkdir(); write(state / "matter.db", "preserve")
        subject = sha256(str(target.resolve()).encode("utf-8"))
        uninstall_paths = [str(target.resolve()), str(state.resolve()), str(ledger.resolve())]
        remove_auth = self.authorization("uninstall", subject, "nonce_uninstall_0000001", uninstall_paths)
        removed = uninstall(target, state, ledger, remove_auth, seal_authorization(remove_auth, host_key), host_key)
        self.assertTrue(removed["state_preserved"]); self.assertTrue((state / "matter.db").is_file()); self.assertFalse(target.exists())
        ledger.unlink()
        with self.assertRaisesRegex(InstallationError, "bootstrap required"):
            install(
                release.envelope, self.public_path, target, ledger, auth,
                seal_authorization(auth, host_key), host_key,
            )

    def test_install_anchor_rejects_rolled_back_valid_ledger_without_touching_target(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        epoch_2 = self.build_release("anchor-epoch-2", 2)
        initialize_ledger(target, ledger, host_key)
        auth_2 = self.authorization("install", epoch_2.package_sha256, "nonce_anchor_epoch_0002", paths)
        install(epoch_2.envelope, self.public_path, target, ledger, auth_2, seal_authorization(auth_2, host_key), host_key)
        old_ledger = ledger.read_bytes()

        epoch_4 = self.build_release("anchor-epoch-4", 4, epoch_2.envelope_sha256)
        auth_4 = self.authorization("install", epoch_4.package_sha256, "nonce_anchor_epoch_0004", paths)
        install(epoch_4.envelope, self.public_path, target, ledger, auth_4, seal_authorization(auth_4, host_key), host_key)
        current_target = (target / "BUILD-MANIFEST.json").read_bytes()

        ledger.write_bytes(old_ledger)
        epoch_3 = self.build_release("anchor-epoch-3", 3, epoch_2.envelope_sha256)
        auth_3 = self.authorization("install", epoch_3.package_sha256, "nonce_anchor_epoch_0003", paths)
        with self.assertRaisesRegex(InstallationError, "anchor.*ledger|ledger.*anchor"):
            install(
                epoch_3.envelope, self.public_path, target, ledger, auth_3,
                seal_authorization(auth_3, host_key), host_key,
            )
        self.assertEqual((target / "BUILD-MANIFEST.json").read_bytes(), current_target)

    def test_install_anchor_deletion_relocation_and_old_chain_are_rejected(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        anchor = ledger.with_name(ledger.name + ".anchor")
        paths = [str(target.resolve()), str(ledger.resolve())]
        first = self.build_release("anchor-integrity-first", 2)
        initialize_ledger(target, ledger, host_key)
        first_auth = self.authorization("install", first.package_sha256, "nonce_anchor_integrity_02", paths)
        install(first.envelope, self.public_path, target, ledger, first_auth, seal_authorization(first_auth, host_key), host_key)
        first_anchor = anchor.read_bytes()
        current_target = (target / "BUILD-MANIFEST.json").read_bytes()
        second = self.build_release("anchor-integrity-second", 3, first.envelope_sha256)

        anchor.unlink()
        missing_auth = self.authorization("install", second.package_sha256, "nonce_anchor_missing_003", paths)
        with self.assertRaisesRegex(InstallationError, "anchor missing"):
            install(second.envelope, self.public_path, target, ledger, missing_auth, seal_authorization(missing_auth, host_key), host_key)
        self.assertEqual((target / "BUILD-MANIFEST.json").read_bytes(), current_target)
        anchor.write_bytes(first_anchor)

        moved_ledger = self.root / "other-state/install-ledger.json"
        moved_anchor = moved_ledger.with_name(moved_ledger.name + ".anchor")
        moved_ledger.parent.mkdir(parents=True)
        shutil.copyfile(ledger, moved_ledger); shutil.copyfile(anchor, moved_anchor)
        moved_paths = [str(target.resolve()), str(moved_ledger.resolve())]
        moved_auth = self.authorization("install", second.package_sha256, "nonce_anchor_relocated_3", moved_paths)
        with self.assertRaisesRegex(InstallationError, "anchor and ledger state disagree"):
            install(second.envelope, self.public_path, target, moved_ledger, moved_auth, seal_authorization(moved_auth, host_key), host_key)

        second_auth = self.authorization("install", second.package_sha256, "nonce_anchor_integrity_03", paths)
        install(second.envelope, self.public_path, target, ledger, second_auth, seal_authorization(second_auth, host_key), host_key)
        anchor.write_bytes(first_anchor)
        third = self.build_release("anchor-integrity-third", 4, second.envelope_sha256)
        third_auth = self.authorization("install", third.package_sha256, "nonce_anchor_old_chain_04", paths)
        with self.assertRaisesRegex(InstallationError, "anchor and ledger state disagree"):
            install(third.envelope, self.public_path, target, ledger, third_auth, seal_authorization(third_auth, host_key), host_key)

    def test_install_authorization_is_closed_and_uninstall_failure_is_non_mutating(self) -> None:
        release = self.build_release("authorization-contract", 2)
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        auth = self.authorization("install", release.package_sha256, "nonce_install_contract_01", paths)
        extra = dict(auth); extra["unexpected"] = True
        with self.assertRaisesRegex(InstallationError, "fields are not closed"):
            install(release.envelope, self.public_path, target, ledger, extra, seal_authorization(extra, host_key), host_key)
        wrong_path = dict(auth); wrong_path["allowed_paths"] = [str(target.resolve())]
        with self.assertRaisesRegex(InstallationError, "path scope mismatch"):
            install(release.envelope, self.public_path, target, ledger, wrong_path, seal_authorization(wrong_path, host_key), host_key)
        revoked = dict(auth); revoked["status"] = "REVOKED"; revoked["revoked_at"] = datetime.now(timezone.utc).isoformat()
        with self.assertRaisesRegex(InstallationError, "issued single-use"):
            install(release.envelope, self.public_path, target, ledger, revoked, seal_authorization(revoked, host_key), host_key)
        bad_nonce = dict(auth); bad_nonce["nonce"] = "short"
        with self.assertRaisesRegex(InstallationError, "nonce invalid"):
            install(release.envelope, self.public_path, target, ledger, bad_nonce, seal_authorization(bad_nonce, host_key), host_key)
        expired = dict(auth); expired["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(InstallationError, "validity window"):
            install(release.envelope, self.public_path, target, ledger, expired, seal_authorization(expired, host_key), host_key)

        target.mkdir(parents=True); write(target / "preserve.txt", "still installed")
        missing_state = self.root / "missing-persistent-state"
        remove_subject = sha256(str(target.resolve()).encode("utf-8"))
        remove_paths = [str(target.resolve()), str(missing_state.resolve()), str(ledger.resolve())]
        remove_auth = self.authorization("uninstall", remove_subject, "nonce_uninstall_contract", remove_paths)
        before = sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file())
        with self.assertRaisesRegex(InstallationError, "must exist before uninstall"):
            uninstall(target, missing_state, ledger, remove_auth, seal_authorization(remove_auth, host_key), host_key)
        after = sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file())
        self.assertEqual(after, before)
        self.assertFalse(ledger.exists())

    def test_install_rejects_package_swap_after_signature_verification(self) -> None:
        release = self.build_release("package-swap", 2)
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        auth = self.authorization(
            "install", release.package_sha256, "nonce_install_package_swap", paths,
        )
        attacker_package = self.root / "attacker.zip"
        attacker_files = {"unsigned.txt": b"not signed by the release key\n"}
        attacker_files["SHA256SUMS.json"] = canonical({
            "schema_version": "1.0",
            "files": [
                {"path": path, "sha256": sha256(raw)}
                for path, raw in sorted(attacker_files.items())
            ],
        })
        _zip(attacker_files, attacker_package, 2)
        initialize_ledger(target, ledger, host_key)

        def verify_then_swap(*args, **kwargs):
            receipt = verify(*args, **kwargs)
            shutil.copyfile(attacker_package, release.package)
            return receipt

        with patch("installer_service.verify", side_effect=verify_then_swap):
            with self.assertRaisesRegex(InstallationError, "changed after verification"):
                install(
                    release.envelope, self.public_path, target, ledger, auth,
                    seal_authorization(auth, host_key), host_key,
                )
        self.assertFalse(target.exists())
        self.assertTrue(ledger.exists())

    def test_install_serializes_concurrent_single_use_authorization(self) -> None:
        release = self.build_release("concurrent-install", 2)
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        auth = self.authorization(
            "install", release.package_sha256, "nonce_install_concurrent_01", paths,
        )
        signature = seal_authorization(auth, host_key)
        initialize_ledger(target, ledger, host_key)
        alternate_ledger = self.root / "alternate-state/install-ledger.json"
        alternate_paths = [str(target.resolve()), str(alternate_ledger.resolve())]
        alternate_auth = self.authorization(
            "install", release.package_sha256,
            "nonce_install_concurrent_02", alternate_paths,
        )
        alternate_signature = seal_authorization(alternate_auth, host_key)
        initialize_ledger(target, alternate_ledger, host_key)
        entered = threading.Event()
        proceed = threading.Event()

        def hold_first_extract(package: bytes, staging: Path) -> str:
            entered.set()
            if not proceed.wait(10):
                raise AssertionError("concurrent install test timed out")
            return _safe_extract(package, staging)

        with patch("installer_service._safe_extract", side_effect=hold_first_extract):
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(
                    install, release.envelope, self.public_path, target, ledger,
                    auth, signature, host_key,
                )
                self.assertTrue(entered.wait(10))
                try:
                    with self.assertRaisesRegex(InstallationError, "already in progress"):
                        install(
                            release.envelope, self.public_path, target, ledger,
                            auth, signature, host_key,
                        )
                    with self.assertRaisesRegex(InstallationError, "already in progress"):
                        install(
                            release.envelope, self.public_path, target, alternate_ledger,
                            alternate_auth, alternate_signature, host_key,
                        )
                    with self.assertRaisesRegex(InstallationError, "already in progress"):
                        initialize_ledger(
                            target, self.root / "third-state/install-ledger.json", host_key,
                        )
                finally:
                    proceed.set()
                self.assertEqual(first.result(timeout=10)["status"], "INSTALLED")

    def test_install_rejects_ledger_under_transaction_paths(self) -> None:
        release = self.build_release("ledger-transaction-path", 2)
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        for suffix in (".previous", ".uninstalling"):
            with self.subTest(suffix=suffix):
                ledger = target.with_name(target.name + suffix) / "install-ledger.json"
                paths = [str(target.resolve()), str(ledger.resolve())]
                auth = self.authorization(
                    "install", release.package_sha256,
                    f"nonce_ledger_reserved_{suffix[1:]}", paths,
                )
                with self.assertRaisesRegex(InstallationError, "transaction path"):
                    install(
                        release.envelope, self.public_path, target, ledger, auth,
                        seal_authorization(auth, host_key), host_key,
                    )
                self.assertFalse(target.exists())
                self.assertFalse(ledger.exists())

    def test_install_post_commit_partial_backup_cleanup_keeps_new_state(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        first = self.build_release("rollback-first", 2)
        first_auth = self.authorization("install", first.package_sha256, "nonce_install_rollback_01", paths)
        initialize_ledger(target, ledger, host_key)
        install(first.envelope, self.public_path, target, ledger, first_auth, seal_authorization(first_auth, host_key), host_key)
        second = self.build_release("rollback-second", 3, first.envelope_sha256)
        second_auth = self.authorization("install", second.package_sha256, "nonce_install_rollback_02", paths)
        backup = target.resolve().with_name(target.name + ".previous")
        real_rmtree = shutil.rmtree

        def fail_backup_cleanup(path, *args, **kwargs):
            if Path(path).resolve() == backup:
                victim = next(candidate for candidate in backup.rglob("*") if candidate.is_file())
                victim.unlink()
                raise OSError("injected backup cleanup failure")
            return real_rmtree(path, *args, **kwargs)

        with patch("installer_service.shutil.rmtree", side_effect=fail_backup_cleanup):
            receipt = install(
                second.envelope, self.public_path, target, ledger, second_auth,
                seal_authorization(second_auth, host_key), host_key,
            )
        self.assertTrue(receipt["cleanup_pending"])
        self.assertEqual(json.loads((target / "BUILD-MANIFEST.json").read_bytes())["release_epoch"], 3)
        self.assertEqual(json.loads(ledger.read_bytes())["minimum_runtime_epoch"], 3)
        self.assertTrue(backup.exists())

        third = self.build_release("rollback-third", 4, second.envelope_sha256)
        third_auth = self.authorization("install", third.package_sha256, "nonce_install_rollback_03", paths)
        completed = install(
            third.envelope, self.public_path, target, ledger, third_auth,
            seal_authorization(third_auth, host_key), host_key,
        )
        self.assertFalse(completed["cleanup_pending"])
        self.assertFalse(backup.exists())

    def test_install_precommit_faults_restore_target_ledger_and_anchor(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        first = self.build_release("fault-first", 2)
        second = self.build_release("fault-second", 3, first.envelope_sha256)
        for phase in ("extract", "promote", "ledger", "anchor"):
            with self.subTest(phase=phase):
                target = self.root / phase / "plugins/legal-harness"
                ledger = self.root / phase / "state/install-ledger.json"
                anchor = ledger.with_name(ledger.name + ".anchor")
                paths = [str(target.resolve()), str(ledger.resolve())]
                initialize_ledger(target, ledger, host_key)
                first_auth = self.authorization("install", first.package_sha256, f"nonce_fault_{phase}_first", paths)
                install(first.envelope, self.public_path, target, ledger, first_auth, seal_authorization(first_auth, host_key), host_key)
                target_before = (target / "BUILD-MANIFEST.json").read_bytes()
                ledger_before, anchor_before = ledger.read_bytes(), anchor.read_bytes()
                second_auth = self.authorization("install", second.package_sha256, f"nonce_fault_{phase}_second", paths)
                failed = False

                def fail_once(function):
                    def wrapped(*args, **kwargs):
                        nonlocal failed
                        if not failed:
                            failed = True
                            raise OSError(f"injected {phase} failure")
                        return function(*args, **kwargs)
                    return wrapped

                real_replace = os.replace

                def fail_promotion(source, destination):
                    if Path(destination).resolve() == target.resolve() and ".install-" in Path(source).name:
                        raise OSError("injected promote failure")
                    return real_replace(source, destination)

                with contextlib.ExitStack() as stack:
                    if phase == "extract":
                        stack.enter_context(patch("installer_service._safe_extract", side_effect=OSError("injected extract failure")))
                    elif phase == "promote":
                        stack.enter_context(patch("installer_service.os.replace", side_effect=fail_promotion))
                    elif phase == "ledger":
                        stack.enter_context(patch("installer_service._write_ledger", side_effect=fail_once(__import__("installer_service")._write_ledger)))
                    else:
                        stack.enter_context(patch("installer_service._write_anchor", side_effect=fail_once(__import__("installer_service")._write_anchor)))
                    with self.assertRaisesRegex(OSError, f"injected {phase} failure"):
                        install(
                            second.envelope, self.public_path, target, ledger, second_auth,
                            seal_authorization(second_auth, host_key), host_key,
                        )
                self.assertEqual((target / "BUILD-MANIFEST.json").read_bytes(), target_before)
                self.assertEqual(ledger.read_bytes(), ledger_before)
                self.assertEqual(anchor.read_bytes(), anchor_before)
                self.assertFalse(target.with_name(target.name + ".previous").exists())

    def test_install_requires_intact_ledger_strict_epoch_and_previous_chain(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        initial = self.build_release("chain-initial", 2)
        initial_auth = self.authorization(
            "install", initial.package_sha256, "nonce_install_chain_0001", paths,
        )
        initialize_ledger(target, ledger, host_key)
        install(
            initial.envelope, self.public_path, target, ledger, initial_auth,
            seal_authorization(initial_auth, host_key), host_key,
        )
        ledger_bytes = ledger.read_bytes()

        ledger.unlink()
        with self.assertRaisesRegex(InstallationError, "ledger missing"):
            install(
                initial.envelope, self.public_path, target, ledger, initial_auth,
                seal_authorization(initial_auth, host_key), host_key,
            )
        ledger.write_bytes(ledger_bytes)

        same_epoch_auth = self.authorization(
            "install", initial.package_sha256, "nonce_install_chain_0002", paths,
        )
        with self.assertRaisesRegex(InstallationError, "strictly increase"):
            install(
                initial.envelope, self.public_path, target, ledger, same_epoch_auth,
                seal_authorization(same_epoch_auth, host_key), host_key,
            )

        broken = self.build_release("chain-broken", 3)
        broken_auth = self.authorization(
            "install", broken.package_sha256, "nonce_install_chain_0003", paths,
        )
        with self.assertRaisesRegex(InstallationError, "previous envelope"):
            install(
                broken.envelope, self.public_path, target, ledger, broken_auth,
                seal_authorization(broken_auth, host_key), host_key,
            )

    def test_install_ledger_tampering_is_rejected(self) -> None:
        host_key = b"host-key-for-tests-only-32-bytes!!"
        target = self.root / "profile/plugins/legal-harness"
        ledger = self.root / "state/install-ledger.json"
        paths = [str(target.resolve()), str(ledger.resolve())]
        initial = self.build_release("ledger-initial", 2)
        initial_auth = self.authorization(
            "install", initial.package_sha256, "nonce_install_ledger_0001", paths,
        )
        initialize_ledger(target, ledger, host_key)
        install(
            initial.envelope, self.public_path, target, ledger, initial_auth,
            seal_authorization(initial_auth, host_key), host_key,
        )
        original = ledger.read_bytes()
        upgrade = self.build_release("ledger-upgrade", 3)

        def remove_consumed_nonce(value: dict[str, object]) -> None:
            value["consumed_nonces"] = []

        def lower_runtime_epoch(value: dict[str, object]) -> None:
            value["minimum_runtime_epoch"] = 0

        def change_event(value: dict[str, object]) -> None:
            events = value["events"]
            assert isinstance(events, list) and isinstance(events[0], dict)
            events[0]["package_sha256"] = "0" * 64

        for index, mutate in enumerate(
            (remove_consumed_nonce, lower_runtime_epoch, change_event), 1,
        ):
            with self.subTest(mutation=mutate.__name__):
                tampered = json.loads(original)
                mutate(tampered)
                ledger.write_bytes(canonical(tampered))
                auth = self.authorization(
                    "install", upgrade.package_sha256,
                    f"nonce_install_ledger_000{index + 1}", paths,
                )
                with self.assertRaisesRegex(InstallationError, "ledger signature invalid"):
                    install(
                        upgrade.envelope, self.public_path, target, ledger, auth,
                        seal_authorization(auth, host_key), host_key,
                    )
                ledger.write_bytes(original)

        ledger.write_bytes(b" " + original)
        auth = self.authorization(
            "install", upgrade.package_sha256, "nonce_install_ledger_0005", paths,
        )
        with self.assertRaisesRegex(InstallationError, "canonical"):
            install(
                upgrade.envelope, self.public_path, target, ledger, auth,
                seal_authorization(auth, host_key), host_key,
            )

    def test_repository_commit_broker_binds_staged_bytes_paths_and_nonce(self) -> None:
        write(self.repo / "change.txt", "one\n")
        run(self.repo, "add", "change.txt")
        sealed = staged_manifest(self.repo)
        self.assertEqual(sealed["schema_version"], "2.0")
        self.assertEqual(sealed["entries"][0]["after_git_mode"], "100644")
        self.assertEqual(sealed["entries"][0]["after_object_type"], "blob")
        self.assertRegex(sealed["entries"][0]["after_blob_oid"], r"^[0-9a-f]{40,64}$")
        host_key = b"commit-broker-key-32-bytes-long!!"
        ledger_path = self.root / "ledger.json"
        auth = self.implementation_authorization(
            sealed, "nonce_commit_0000000001", ["change.txt"], ledger_path,
        )
        with self.assertRaisesRegex(CommitBrokerError, "key too short"):
            commit(self.repo, auth, "0" * 64, b"short", sealed, "bad", ledger_path)
        with self.assertRaisesRegex(CommitBrokerError, "host-sealed"):
            commit(self.repo, auth, "0" * 64, host_key, sealed, "bad", ledger_path)
        extra = dict(auth)
        extra["unexpected"] = True
        with self.assertRaisesRegex(CommitBrokerError, "fields are not closed"):
            commit(
                self.repo, extra, seal_commit_authorization(extra, host_key), host_key,
                sealed, "bad", ledger_path,
            )
        bad = dict(auth)
        bad["allowed_paths"] = ["other.txt"]
        with self.assertRaisesRegex(CommitBrokerError, "outside authorization"):
            commit(self.repo, bad, seal_commit_authorization(bad, host_key), host_key, sealed, "bad", ledger_path)
        initialize_commit_ledger(self.repo, ledger_path, host_key)
        receipt = commit(
            self.repo, auth, seal_commit_authorization(auth, host_key), host_key,
            sealed, "broker commit", ledger_path,
        )
        self.assertEqual(receipt["base_commit"], sealed["base_commit"])
        self.assertEqual(run(self.repo, "status", "--porcelain"), "")
        ledger = json.loads(ledger_path.read_bytes())
        self.assertRegex(ledger["ledger_hmac"], r"^[0-9a-f]{64}$")

        write(self.repo / "change.txt", "two\n")
        run(self.repo, "add", "change.txt")
        replay_sealed = staged_manifest(self.repo)
        replay_auth = self.implementation_authorization(
            replay_sealed, "nonce_commit_0000000001", ["change.txt"], ledger_path,
        )
        moved_ledger = self.root / "moved-ledger.json"
        moved_ledger.write_bytes(ledger_path.read_bytes())
        moved_auth = self.implementation_authorization(
            replay_sealed, "nonce_commit_moved_ledger", ["change.txt"], moved_ledger,
        )
        with self.assertRaisesRegex(CommitBrokerError, "ledger scope"):
            commit(
                self.repo, moved_auth, seal_commit_authorization(moved_auth, host_key), host_key,
                replay_sealed, "moved ledger replay", moved_ledger,
            )
        with self.assertRaisesRegex(CommitBrokerError, "does not bind repository, branch, ledger"):
            commit(
                self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key), host_key,
                replay_sealed, "alternate ledger replay", self.root / "alternate-ledger.json",
            )
        run(self.repo, "switch", "-c", "scope-test")
        try:
            with self.assertRaisesRegex(CommitBrokerError, "does not bind repository, branch, ledger"):
                commit(
                    self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key), host_key,
                    replay_sealed, "alternate branch replay", ledger_path,
                )
            branch_auth = self.implementation_authorization(
                replay_sealed, "nonce_commit_branch_ledger", ["change.txt"], ledger_path,
            )
            with self.assertRaisesRegex(CommitBrokerError, "ledger scope"):
                commit(
                    self.repo, branch_auth, seal_commit_authorization(branch_auth, host_key), host_key,
                    replay_sealed, "wrong branch ledger", ledger_path,
                )
        finally:
            run(self.repo, "switch", "main")
        lock_path = ledger_path.with_name(ledger_path.name + ".lock")
        lock_path.mkdir()
        try:
            with self.assertRaisesRegex(CommitBrokerError, "already in progress"):
                commit(
                    self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key),
                    host_key, replay_sealed, "concurrent replay", ledger_path,
                )
        finally:
            lock_path.rmdir()
        bootstrap_ledger = self.root / "bootstrap-race-ledger.json"
        bootstrap_lock = bootstrap_ledger.with_name(bootstrap_ledger.name + ".lock")
        bootstrap_lock.mkdir()
        try:
            with self.assertRaisesRegex(CommitBrokerError, "already in progress"):
                initialize_commit_ledger(self.repo, bootstrap_ledger, host_key)
        finally:
            bootstrap_lock.rmdir()
        with self.assertRaisesRegex(CommitBrokerError, "authorization replay"):
            commit(
                self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key),
                host_key, replay_sealed, "replay", ledger_path,
            )

        original_ledger = ledger_path.read_bytes()
        for field in ("consumed_nonces", "receipts"):
            with self.subTest(tampered_field=field):
                tampered = json.loads(original_ledger)
                if field == "consumed_nonces":
                    tampered[field] = []
                else:
                    tampered[field][0]["tree_hash"] = "0" * 40
                ledger_path.write_bytes(canonical(tampered))
                with self.assertRaisesRegex(CommitBrokerError, "ledger signature invalid"):
                    commit(
                        self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key),
                        host_key, replay_sealed, "tampered ledger", ledger_path,
                    )
                ledger_path.write_bytes(original_ledger)
        ledger_path.unlink()
        with self.assertRaisesRegex(CommitBrokerError, "bootstrap required"):
            commit(
                self.repo, replay_auth, seal_commit_authorization(replay_auth, host_key),
                host_key, replay_sealed, "missing ledger replay", ledger_path,
            )

    def test_repository_commit_broker_rejects_mode_swap_symlink_and_gitlink(self) -> None:
        host_key = b"commit-broker-key-32-bytes-long!!"
        ledger = self.root / "mode-ledger.json"
        write(self.repo / "mode.txt", "content\n")
        run(self.repo, "add", "mode.txt")
        sealed = staged_manifest(self.repo)
        auth = self.implementation_authorization(
            sealed, "nonce_commit_mode_000001", ["mode.txt"], ledger,
        )
        run(self.repo, "update-index", "--chmod=+x", "mode.txt")
        with self.assertRaisesRegex(CommitBrokerError, "staged bytes do not equal sealed diff"):
            commit(
                self.repo, auth, seal_commit_authorization(auth, host_key), host_key,
                sealed, "mode swap", ledger,
            )
        run(self.repo, "reset", "--hard", "HEAD")

        write(self.repo / "object-source.txt", "target\n")
        blob_oid = run(self.repo, "hash-object", "-w", "object-source.txt")
        for mode, object_id, path in (
            ("120000", blob_oid, "symlink-entry"),
            ("160000", self.commit, "gitlink-entry"),
        ):
            with self.subTest(mode=mode):
                run(self.repo, "update-index", "--add", "--cacheinfo", f"{mode},{object_id},{path}")
                with self.assertRaisesRegex(CommitBrokerError, "unsupported staged Git mode"):
                    staged_manifest(self.repo)
                run(self.repo, "reset", "--hard", "HEAD")

    def test_repository_commit_broker_ignores_repo_hooks_and_commits_only_sealed_tree(self) -> None:
        write(self.repo / "nested" / "authorized.txt", "approved\n")
        write(self.repo / "unauthorized.txt", "must remain untracked\n")
        run(self.repo, "add", "nested/authorized.txt")
        sealed = staged_manifest(self.repo)
        ledger = self.root / "commit-ledger.json"
        auth = self.implementation_authorization(
            sealed, "nonce_commit_hook_0001", ["nested/authorized.txt"], ledger,
        )
        host_key = b"commit-broker-key-32-bytes-long!!"
        hooks = self.root / "hostile-hooks"
        hooks.mkdir()
        hook = hooks / "pre-commit"
        write(hook, "#!/bin/sh\ngit add unauthorized.txt\n")
        hook.chmod(0o755)
        run(self.repo, "config", "core.hooksPath", str(hooks))
        initialize_commit_ledger(self.repo, ledger, host_key)

        with patch.dict(
            os.environ,
            {
                "GIT_INDEX_FILE": str(self.root / "attacker-index"),
                "GIT_DIR": str(self.root / "attacker-git-dir"),
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.hooksPath",
                "GIT_CONFIG_VALUE_0": str(hooks),
            },
        ):
            receipt = commit(
                self.repo, auth, seal_commit_authorization(auth, host_key), host_key,
                sealed, "broker commit", ledger,
            )
        self.assertEqual(receipt["commit_hash"], run(self.repo, "rev-parse", "HEAD"))
        committed = run(self.repo, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(committed, ["nested/authorized.txt"])
        self.assertEqual(run(self.repo, "status", "--short", "unauthorized.txt"), "?? unauthorized.txt")

        head_before = run(self.repo, "rev-parse", "HEAD")
        write(self.repo / "nested" / "second.txt", "approved second change\n")
        run(self.repo, "add", "nested/second.txt")
        second_sealed = staged_manifest(self.repo)
        second_auth = self.implementation_authorization(
            second_sealed, "nonce_commit_hook_0002", ["nested/second.txt"], ledger,
        )
        ledger.write_bytes(b" " + ledger.read_bytes())
        with self.assertRaisesRegex(CommitBrokerError, "canonical"):
            commit(
                self.repo, second_auth, seal_commit_authorization(second_auth, host_key), host_key,
                second_sealed, "second broker commit", ledger,
            )
        self.assertEqual(run(self.repo, "rev-parse", "HEAD"), head_before)


if __name__ == "__main__":
    unittest.main()
