#!/usr/bin/env python3
"""Build and verify a deterministic, externally signed production package."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


ROOT = Path(__file__).resolve().parents[2]
ZIP_MIN_EPOCH = 315532800
GENERATED_PACKAGE_MEMBERS = frozenset(
    {"BUILD-MANIFEST.json", "PROVENANCE.json", "SBOM.cdx.json", "SHA256SUMS.json"}
)
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
GIT_OBJECT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
LOCK_PIN_PATTERN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)(?:\s+(.*))?$")
LOCK_HASH_PATTERN = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")
WINDOWS_DEVICE_NAME = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$", re.IGNORECASE)
WINDOWS_FORBIDDEN_PATH_CHARS = frozenset('<>:"|?*')
RUNTIME_STATE_SCHEMA = 8
ENVELOPE_FIELDS = frozenset({
    "schema_version", "release_identity", "release_epoch", "previous_release_envelope_hash",
    "package_file", "package_sha256", "source_commit", "source_tree", "key_id",
    "minimum_state_schema", "maximum_state_schema", "gate_registry_sha256", "signature",
})


class ReleaseError(RuntimeError):
    pass


def canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def release_key_id(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return f"ed25519-{sha256(raw)}"


def git(repo: Path, *args: str, text: bool = False) -> bytes | str:
    executable = shutil.which("git")
    if executable is None:
        raise ReleaseError("trusted Git executable unavailable")
    environment = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
    })
    result = subprocess.run(
        [
            str(Path(executable).resolve()),
            "-c", f"core.hooksPath={os.devnull}",
            "-c", "core.fsmonitor=false",
            "-C", str(repo), *args,
        ],
        capture_output=True,
        check=False,
        env=environment,
    )
    if result.returncode:
        raise ReleaseError(result.stderr.decode("utf-8", "replace").strip() or "git command failed")
    return result.stdout.decode("utf-8") if text else result.stdout


def _commit(repo: Path, revision: str) -> str:
    commit = str(git(repo, "rev-parse", f"{revision}^{{commit}}", text=True)).strip()
    if len(commit) != 40 or any(ch not in "0123456789abcdef" for ch in commit):
        raise ReleaseError("source_commit must be a full Git object id")
    return commit


def _tree(repo: Path, commit: str) -> str:
    tree = str(git(repo, "rev-parse", f"{commit}^{{tree}}", text=True)).strip()
    if len(tree) != 40:
        raise ReleaseError("source_tree unavailable")
    return tree


def _blob(repo: Path, commit: str, path: str) -> bytes:
    return bytes(git(repo, "show", f"{commit}:{path}"))


def _tree_entries(repo: Path, commit: str) -> dict[str, tuple[str, str]]:
    raw = bytes(git(repo, "ls-tree", "-r", "-z", "--full-tree", commit))
    entries: dict[str, tuple[str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, separator, path_bytes = record.partition(b"\t")
        parts = metadata.split(b" ")
        if not separator or len(parts) != 3 or not path_bytes:
            raise ReleaseError("malformed NUL-delimited Git tree entry")
        try:
            mode = parts[0].decode("ascii")
            object_type = parts[1].decode("ascii")
            path = path_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ReleaseError("Git tree metadata and paths must be UTF-8") from exc
        if path in entries:
            raise ReleaseError(f"duplicate Git tree path: {path}")
        entries[path] = (mode, object_type)
    return entries


def _validate_package_path(path: str) -> None:
    if not path or "\0" in path or "\\" in path:
        raise ReleaseError(f"unsafe package path: {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or pure.as_posix() != path:
        raise ReleaseError(f"unsafe package path: {path}")
    if any(
        any(ord(character) < 32 or character in WINDOWS_FORBIDDEN_PATH_CHARS for character in part)
        or part.endswith((" ", "."))
        or WINDOWS_DEVICE_NAME.fullmatch(part.rstrip(" .").split(".", 1)[0]) is not None
        for part in pure.parts
    ):
        raise ReleaseError(f"package path is not Windows-safe: {path}")


def _selected(entries: dict[str, tuple[str, str]], policy: dict[str, Any]) -> list[str]:
    required_keys = {"schema_version", "exact_files", "prefixes", "forbidden_prefixes"}
    if set(policy) != required_keys or policy.get("schema_version") != "1.0":
        raise ReleaseError("package allowlist contract is not closed")
    exact_values = policy.get("exact_files")
    prefixes = policy.get("prefixes")
    forbidden_values = policy.get("forbidden_prefixes")
    if not isinstance(exact_values, list) or not exact_values or not all(isinstance(path, str) for path in exact_values):
        raise ReleaseError("package exact_files must be a non-empty string array")
    if prefixes != []:
        raise ReleaseError("package allowlist must be exact-only; prefixes are forbidden")
    if not isinstance(forbidden_values, list) or not all(isinstance(path, str) for path in forbidden_values):
        raise ReleaseError("package forbidden_prefixes must be a string array")
    if len(exact_values) != len(set(exact_values)):
        raise ReleaseError("duplicate package exact path")
    folded: dict[str, str] = {
        member.casefold(): member for member in GENERATED_PACKAGE_MEMBERS
    }
    for path in exact_values:
        _validate_package_path(path)
        if path in GENERATED_PACKAGE_MEMBERS:
            raise ReleaseError(f"generated package member cannot be selected from Git: {path}")
        previous = folded.setdefault(path.casefold(), path)
        if previous != path:
            if previous in GENERATED_PACKAGE_MEMBERS:
                raise ReleaseError(f"generated package member alias cannot be selected: {previous}, {path}")
            raise ReleaseError(f"case-insensitive package path collision: {previous}, {path}")
    exact = set(exact_values)
    forbidden = tuple(forbidden_values)
    rejected = sorted(path for path in exact if path.startswith(forbidden))
    if rejected:
        raise ReleaseError(f"forbidden package paths selected: {rejected}")
    missing = sorted(exact - set(entries))
    if missing:
        raise ReleaseError(f"allowlist exact files missing: {missing}")
    tree_manuals = {path for path in entries if path.startswith("manuals/") and path.endswith(".md")}
    selected_manuals = {path for path in exact if path.startswith("manuals/") and path.endswith(".md")}
    if tree_manuals != selected_manuals:
        raise ReleaseError(f"tracked manuals and package allowlist differ: {sorted(tree_manuals ^ selected_manuals)}")
    for path in exact:
        mode, object_type = entries[path]
        if mode != "100644" or object_type != "blob":
            raise ReleaseError(f"unsupported Git object mode for package path: {path}:{mode}:{object_type}")
    return sorted(exact)


def _zip_timestamp(epoch: int) -> tuple[int, int, int, int, int, int]:
    stamp = datetime.fromtimestamp(max(epoch, ZIP_MIN_EPOCH), timezone.utc)
    return (stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second - stamp.second % 2)


def _zip(files: dict[str, bytes], output: Path, epoch: int) -> None:
    if output.exists():
        raise ReleaseError(f"refuse overwrite: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(files):
            item = zipfile.ZipInfo(path, _zip_timestamp(epoch))
            item.compress_type = zipfile.ZIP_DEFLATED
            item.external_attr = 0o100644 << 16
            item.create_system = 3
            archive.writestr(item, files[path], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _dependencies(lock: bytes) -> list[dict[str, object]]:
    try:
        lines = lock.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise ReleaseError("requirements.lock must be UTF-8") from exc
    logical_lines: list[str] = []
    pending: list[str] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        continued = line.endswith("\\")
        if continued:
            line = line[:-1].rstrip()
        pending.append(line)
        if not continued:
            logical_lines.append(" ".join(pending))
            pending = []
    if pending:
        raise ReleaseError("requirements.lock has a dangling continuation")

    components: list[dict[str, object]] = []
    seen_names: set[str] = set()
    for line in logical_lines:
        match = LOCK_PIN_PATTERN.fullmatch(line)
        if not match:
            raise ReleaseError(f"requirements.lock entry is not an exact pin: {line}")
        raw_name, version, options = match.groups()
        name = re.sub(r"[-_.]+", "-", raw_name).lower()
        if name in seen_names:
            raise ReleaseError(f"duplicate requirements.lock project: {name}")
        tokens = options.split() if options else []
        hashes: list[str] = []
        for token in tokens:
            hash_match = LOCK_HASH_PATTERN.fullmatch(token)
            if not hash_match:
                raise ReleaseError(f"requirements.lock contains a non-hash option: {token}")
            hashes.append(hash_match.group(1))
        if not hashes or len(hashes) != len(set(hashes)):
            raise ReleaseError(f"requirements.lock hashes missing or duplicated: {name}")
        seen_names.add(name)
        purl = f"pkg:pypi/{name}@{version}"
        components.append(
            {
                "type": "library",
                "bom-ref": purl,
                "name": name,
                "version": version,
                "purl": purl,
                "hashes": [{"alg": "SHA-256", "content": digest} for digest in sorted(hashes)],
            }
        )
    if not components:
        raise ReleaseError("requirements.lock contains no dependencies")
    return sorted(components, key=lambda component: str(component["name"]))


def _digest_rows(value: object, *, include_bytes: bool, label: str) -> dict[str, dict[str, object]]:
    if not isinstance(value, list):
        raise ReleaseError(f"{label} rows must be an array")
    rows: dict[str, dict[str, object]] = {}
    expected_keys = {"path", "sha256", "bytes"} if include_bytes else {"path", "sha256"}
    ordered_paths: list[str] = []
    for row in value:
        if not isinstance(row, dict) or set(row) != expected_keys:
            raise ReleaseError(f"{label} row contract is not closed")
        path = row.get("path")
        digest = row.get("sha256")
        if not isinstance(path, str) or not isinstance(digest, str) or not SHA256_PATTERN.fullmatch(digest):
            raise ReleaseError(f"{label} row is invalid")
        _validate_package_path(path)
        if include_bytes and (not isinstance(row.get("bytes"), int) or isinstance(row.get("bytes"), bool) or row["bytes"] < 0):
            raise ReleaseError(f"{label} byte count is invalid: {path}")
        if path in rows:
            raise ReleaseError(f"duplicate {label} path: {path}")
        rows[path] = row
        ordered_paths.append(path)
    if ordered_paths != sorted(ordered_paths):
        raise ReleaseError(f"{label} paths are not canonical")
    return rows


def _json_member(archive: zipfile.ZipFile, path: str) -> dict[str, Any]:
    try:
        value = json.loads(archive.read(path))
    except (KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ReleaseError(f"invalid package JSON member: {path}") from exc
    if not isinstance(value, dict):
        raise ReleaseError(f"package JSON member must be an object: {path}")
    return value


def _canonical_envelope(raw: bytes) -> dict[str, Any]:
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ReleaseError(f"duplicate release envelope field: {key}")
            value[key] = item
        return value

    def reject_constant(value: str) -> object:
        raise ReleaseError(f"invalid release envelope constant: {value}")

    try:
        value = json.loads(
            raw,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError("release envelope JSON invalid") from exc
    if not isinstance(value, dict):
        raise ReleaseError("release envelope must be an object")
    if raw != canonical(value):
        raise ReleaseError("release envelope must use canonical JSON bytes")
    return value


def _verify_archive_contract(archive: zipfile.ZipFile, envelope: dict[str, Any]) -> None:
    infos = archive.infolist()
    names = [info.filename for info in infos]
    if names != sorted(names) or len(names) != len(set(names)):
        raise ReleaseError("non-canonical archive ordering")
    if len(names) != len({name.casefold() for name in names}):
        raise ReleaseError("case-insensitive archive member collision")
    if not GENERATED_PACKAGE_MEMBERS.issubset(names):
        raise ReleaseError("generated package members are incomplete")
    expected_timestamp = _zip_timestamp(int(envelope["release_epoch"]))
    for info in infos:
        _validate_package_path(info.filename)
        mode = (info.external_attr >> 16) & 0xFFFF
        if info.is_dir() or info.create_system != 3 or mode != 0o100644:
            raise ReleaseError(f"non-canonical archive member mode: {info.filename}")
        if info.date_time != expected_timestamp or info.compress_type != zipfile.ZIP_DEFLATED or info.extra:
            raise ReleaseError(f"non-canonical archive metadata: {info.filename}")
    if archive.comment:
        raise ReleaseError("non-canonical archive comment")

    sums = _json_member(archive, "SHA256SUMS.json")
    if set(sums) != {"schema_version", "files"} or sums.get("schema_version") != "1.0":
        raise ReleaseError("SHA256SUMS contract is not closed")
    sum_rows = _digest_rows(sums.get("files"), include_bytes=False, label="SHA256SUMS")
    expected_sum_paths = set(names) - {"SHA256SUMS.json"}
    if set(sum_rows) != expected_sum_paths:
        raise ReleaseError("archive member set does not match SHA256SUMS")
    for path, row in sum_rows.items():
        if sha256(archive.read(path)) != row["sha256"]:
            raise ReleaseError(f"archive member digest mismatch: {path}")

    manifest = _json_member(archive, "BUILD-MANIFEST.json")
    required_manifest_keys = {"schema_version", "source_commit", "source_tree", "release_epoch", "allowlist_sha256", "files"}
    if set(manifest) != required_manifest_keys or manifest.get("schema_version") != "1.0":
        raise ReleaseError("build manifest contract is not closed")
    for field in ("source_commit", "source_tree", "release_epoch"):
        if manifest.get(field) != envelope.get(field):
            raise ReleaseError(f"build manifest does not match envelope: {field}")
    manifest_rows = _digest_rows(manifest.get("files"), include_bytes=True, label="build manifest")
    source_paths = set(names) - GENERATED_PACKAGE_MEMBERS
    if set(manifest_rows) != source_paths:
        raise ReleaseError("build manifest source file set mismatch")
    for path, row in manifest_rows.items():
        raw = archive.read(path)
        if len(raw) != row["bytes"] or sha256(raw) != row["sha256"]:
            raise ReleaseError(f"build manifest source mismatch: {path}")

    policy = _json_member(archive, "rules/package-allowlist.json")
    if manifest.get("allowlist_sha256") != sha256(canonical(policy)):
        raise ReleaseError("build manifest allowlist digest mismatch")
    selected = _selected({path: ("100644", "blob") for path in source_paths}, policy)
    if set(selected) != source_paths:
        raise ReleaseError("archive source file set does not match exact allowlist")

    sbom = _json_member(archive, "SBOM.cdx.json")
    if sbom.get("bomFormat") != "CycloneDX" or sbom.get("specVersion") != "1.5":
        raise ReleaseError("SBOM contract is invalid")
    if sbom.get("components") != _dependencies(archive.read("requirements.lock")):
        raise ReleaseError("SBOM dependency closure does not match requirements.lock")

    provenance = _json_member(archive, "PROVENANCE.json")
    expected_provenance = {
        "schema_version": "1.0",
        "builder": "tools/release/production_release.py",
        "source_commit": envelope["source_commit"],
        "source_tree": envelope["source_tree"],
        "release_epoch": envelope["release_epoch"],
        "allowlist_sha256": manifest["allowlist_sha256"],
    }
    if provenance != expected_provenance:
        raise ReleaseError("provenance does not match envelope and manifest")
    if envelope["gate_registry_sha256"] != sha256(archive.read("rules/production-gates.yaml")):
        raise ReleaseError("gate registry digest mismatch")


@dataclass(frozen=True)
class BuildResult:
    package: Path
    envelope: Path
    package_sha256: str
    envelope_sha256: str


def build(
    repo: Path,
    revision: str,
    output_dir: Path,
    private_key_path: Path,
    key_id: str,
    release_epoch: int,
    previous_release_envelope_hash: str,
) -> BuildResult:
    repo = repo.resolve()
    output_dir = output_dir.resolve()
    if repo == output_dir or repo in output_dir.parents:
        raise ReleaseError("output must be outside source repository")
    private_key_path = private_key_path.resolve()
    if private_key_path == repo or repo in private_key_path.parents:
        raise ReleaseError("private signing key must remain outside source repository")
    if release_epoch < 1:
        raise ReleaseError("release_epoch must be positive")
    if SHA256_PATTERN.fullmatch(previous_release_envelope_hash) is None:
        raise ReleaseError("previous release envelope hash must be SHA-256")
    if re.fullmatch(r"[A-Za-z0-9._-]{1,128}", key_id) is None:
        raise ReleaseError("release key_id invalid")
    signing_key = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
    if not isinstance(signing_key, Ed25519PrivateKey):
        raise ReleaseError("release key must be Ed25519")
    if key_id != release_key_id(signing_key.public_key()):
        raise ReleaseError("release key_id does not match signing key identity")
    commit = _commit(repo, revision)
    tree = _tree(repo, commit)
    policy = json.loads(_blob(repo, commit, "rules/package-allowlist.json"))
    selected = _selected(_tree_entries(repo, commit), policy)
    files = {path: _blob(repo, commit, path) for path in selected}
    allowlist_hash = sha256(canonical(policy))
    manifest = {
        "schema_version": "1.0", "source_commit": commit, "source_tree": tree,
        "release_epoch": release_epoch, "allowlist_sha256": allowlist_hash,
        "files": [{"path": path, "sha256": sha256(files[path]), "bytes": len(files[path])} for path in sorted(files)],
    }
    sbom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "metadata": {"component": {"type": "application", "name": "legal-harness", "version": str(release_epoch)}},
            "components": _dependencies(files["requirements.lock"])}
    provenance = {"schema_version": "1.0", "builder": "tools/release/production_release.py",
                  "source_commit": commit, "source_tree": tree, "release_epoch": release_epoch,
                  "allowlist_sha256": allowlist_hash}
    files["BUILD-MANIFEST.json"] = canonical(manifest)
    files["SBOM.cdx.json"] = canonical(sbom)
    files["PROVENANCE.json"] = canonical(provenance)
    sums = [{"path": path, "sha256": sha256(raw)} for path, raw in sorted(files.items())]
    files["SHA256SUMS.json"] = canonical({"schema_version": "1.0", "files": sums})
    output_dir.mkdir(parents=True, exist_ok=False)
    package = output_dir / "legal-harness-production.zip"
    _zip(files, package, release_epoch)
    package_hash = sha256(package.read_bytes())
    unsigned = {
        "schema_version": "1.0", "release_identity": f"legal-harness:{release_epoch}:{commit[:12]}",
        "release_epoch": release_epoch, "previous_release_envelope_hash": previous_release_envelope_hash,
        "package_file": package.name, "package_sha256": package_hash, "source_commit": commit,
        "source_tree": tree, "key_id": key_id,
        "minimum_state_schema": RUNTIME_STATE_SCHEMA, "maximum_state_schema": RUNTIME_STATE_SCHEMA,
        "gate_registry_sha256": sha256(files["rules/production-gates.yaml"]),
    }
    signature = base64.b64encode(signing_key.sign(canonical(unsigned))).decode("ascii")
    envelope_data = {**unsigned, "signature": signature}
    envelope = output_dir / "release-envelope.json"
    envelope.write_bytes(canonical(envelope_data))
    return BuildResult(package, envelope, package_hash, sha256(envelope.read_bytes()))


def verify(envelope_path: Path, public_key_path: Path, revoked_key_ids: set[str] | None = None) -> dict[str, Any]:
    envelope_path = envelope_path.resolve()
    envelope_raw = envelope_path.read_bytes()
    signed_value = _canonical_envelope(envelope_raw)
    if not isinstance(signed_value, dict) or set(signed_value) != ENVELOPE_FIELDS:
        raise ReleaseError("release envelope contract is not closed")
    signature = signed_value.get("signature")
    if not isinstance(signature, str):
        raise ReleaseError("release signature missing")
    value = {key: item for key, item in signed_value.items() if key != "signature"}
    epoch = value.get("release_epoch")
    source_commit = value.get("source_commit")
    if (
        value.get("schema_version") != "1.0"
        or isinstance(epoch, bool)
        or not isinstance(epoch, int)
        or epoch < 1
        or not isinstance(source_commit, str)
        or GIT_OBJECT_PATTERN.fullmatch(source_commit) is None
        or not isinstance(value.get("source_tree"), str)
        or GIT_OBJECT_PATTERN.fullmatch(value["source_tree"]) is None
        or not isinstance(value.get("previous_release_envelope_hash"), str)
        or SHA256_PATTERN.fullmatch(value["previous_release_envelope_hash"]) is None
        or not isinstance(value.get("package_sha256"), str)
        or SHA256_PATTERN.fullmatch(value["package_sha256"]) is None
        or not isinstance(value.get("gate_registry_sha256"), str)
        or SHA256_PATTERN.fullmatch(value["gate_registry_sha256"]) is None
        or not isinstance(value.get("key_id"), str)
        or re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value["key_id"]) is None
        or value.get("minimum_state_schema") != RUNTIME_STATE_SCHEMA
        or value.get("maximum_state_schema") != RUNTIME_STATE_SCHEMA
        or value.get("release_identity") != f"legal-harness:{epoch}:{source_commit[:12]}"
    ):
        raise ReleaseError("release envelope values are invalid")
    public_key = serialization.load_pem_public_key(public_key_path.read_bytes())
    if not isinstance(public_key, Ed25519PublicKey):
        raise ReleaseError("trust key must be Ed25519")
    if value["key_id"] != release_key_id(public_key):
        raise ReleaseError("release key_id does not match trust key identity")
    if value["key_id"] in (revoked_key_ids or set()):
        raise ReleaseError("release key is revoked")
    try:
        public_key.verify(base64.b64decode(signature, validate=True), canonical(value))
    except Exception as exc:
        raise ReleaseError("release signature invalid") from exc
    package_file = value.get("package_file")
    if package_file != "legal-harness-production.zip":
        raise ReleaseError("release package_file must be the canonical basename")
    package = envelope_path.parent / package_file
    if not package.is_file() or sha256(package.read_bytes()) != value["package_sha256"]:
        raise ReleaseError("package digest mismatch")
    with zipfile.ZipFile(package) as archive:
        _verify_archive_contract(archive, value)
    return {**value, "signature": signature, "envelope_sha256": sha256(envelope_raw)}


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--repo", type=Path, default=ROOT)
    build_parser.add_argument("--revision", required=True)
    build_parser.add_argument("--output", type=Path, required=True)
    build_parser.add_argument("--private-key", type=Path, required=True)
    build_parser.add_argument("--key-id", required=True)
    build_parser.add_argument("--release-epoch", type=int, required=True)
    build_parser.add_argument("--previous", required=True)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--envelope", type=Path, required=True)
    verify_parser.add_argument("--public-key", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        result = build(args.repo, args.revision, args.output, args.private_key, args.key_id, args.release_epoch, args.previous)
        print(canonical({"package": str(result.package), "envelope": str(result.envelope),
                         "package_sha256": result.package_sha256, "envelope_sha256": result.envelope_sha256}).decode("utf-8"), end="")
    else:
        print(canonical(verify(args.envelope, args.public_key)).decode("utf-8"), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
