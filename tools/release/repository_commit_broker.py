#!/usr/bin/env python3
"""Create a local commit only from host-sealed authorization and staged bytes."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator


AUTHORIZATION_FIELDS = {
    "schema_version", "authorization_id", "authorization_kind", "subject_ref",
    "user_message_hash", "nonce", "issued_at", "expires_at", "single_use",
    "allowed_paths", "allowed_operations", "revoked_at", "status",
}
LEDGER_PAYLOAD_FIELDS = {
    "schema_version", "repository_root", "branch_ref", "consumption_ledger",
    "consumed_nonces", "receipts",
}
LEDGER_FIELDS = {*LEDGER_PAYLOAD_FIELDS, "ledger_hmac"}
RECEIPT_FIELDS = {
    "schema_version", "receipt_id", "broker_identity", "authorization_id",
    "authorization_hash", "sealed_diff_hash", "base_commit", "commit_hash",
    "tree_hash", "nonce", "created_at", "broker_signature",
}
REGULAR_FILE_MODES = {"100644", "100755"}
GIT_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
WINDOWS_DEVICE_NAME = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$", re.IGNORECASE)
WINDOWS_FORBIDDEN_PATH_CHARS = frozenset('<>:"|?*')


class CommitBrokerError(RuntimeError):
    pass


def canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _require_host_key(host_key: bytes) -> None:
    if len(host_key) < 32:
        raise CommitBrokerError("host authorization key too short")


def seal_authorization(value: dict[str, Any], host_key: bytes) -> str:
    _require_host_key(host_key)
    return hmac.new(host_key, canonical(value), hashlib.sha256).hexdigest()


def _git_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
    })
    if extra:
        environment.update(extra)
    return environment


def _git(
    repo: Path,
    *args: str,
    input_bytes: bytes | None = None,
    extra_environment: dict[str, str] | None = None,
) -> bytes:
    executable = shutil.which("git")
    if executable is None:
        raise CommitBrokerError("trusted Git executable unavailable")
    result = subprocess.run(
        [
            str(Path(executable).resolve()),
            "-c", f"core.hooksPath={os.devnull}",
            "-c", "core.fsmonitor=false",
            "-C", str(repo),
            *args,
        ],
        input=input_bytes,
        capture_output=True,
        check=False,
        env=_git_environment(extra_environment),
    )
    if result.returncode:
        raise CommitBrokerError(result.stderr.decode("utf-8", "replace").strip() or "git failed")
    return result.stdout


def _canonical_repo_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise CommitBrokerError("authorization path invalid")
    path = PurePosixPath(value)
    if (
        value == "."
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise CommitBrokerError("authorization path invalid")
    if any(
        any(ord(character) < 32 or character in WINDOWS_FORBIDDEN_PATH_CHARS for character in part)
        or part.endswith((" ", "."))
        or WINDOWS_DEVICE_NAME.fullmatch(part.rstrip(" .").split(".", 1)[0]) is not None
        for part in path.parts
    ):
        raise CommitBrokerError("authorization path is not Windows-safe")
    return value


def _staged_object(repo: Path, mode: str, object_id: str, side: str) -> dict[str, str | None]:
    if mode == "000000":
        if GIT_OBJECT_ID.fullmatch(object_id) is None or set(object_id) != {"0"}:
            raise CommitBrokerError(f"invalid absent staged {side} object")
        return {
            f"{side}_git_mode": None,
            f"{side}_object_type": None,
            f"{side}_blob_oid": None,
            f"{side}_sha256": None,
        }
    if mode not in REGULAR_FILE_MODES:
        raise CommitBrokerError(f"unsupported staged Git mode: {mode}")
    if GIT_OBJECT_ID.fullmatch(object_id) is None:
        raise CommitBrokerError(f"invalid staged Git object id: {object_id}")
    object_type = _git(repo, "cat-file", "-t", object_id).decode("ascii").strip()
    if object_type != "blob":
        raise CommitBrokerError(f"unsupported staged Git object type: {object_type}")
    blob = _git(repo, "cat-file", "blob", object_id)
    return {
        f"{side}_git_mode": mode,
        f"{side}_object_type": object_type,
        f"{side}_blob_oid": object_id,
        f"{side}_sha256": hashlib.sha256(blob).hexdigest(),
    }


def _manifest_from_raw(repo: Path, base: str, raw: bytes) -> dict[str, Any]:
    tokens = raw.split(b"\0")
    entries: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for index in range(0, len(tokens) - 1, 2):
        header_bytes, path_bytes = tokens[index], tokens[index + 1]
        if not header_bytes and not path_bytes:
            continue
        try:
            header = header_bytes.decode("ascii")
            path = path_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise CommitBrokerError("staged diff contains an invalid encoded path or header") from error
        match = re.fullmatch(
            r":([0-9]{6}) ([0-9]{6}) ([0-9a-f]+) ([0-9a-f]+) ([AMD])", header,
        )
        if match is None:
            raise CommitBrokerError(f"unsupported staged diff record: {header}")
        before_mode, after_mode, before_id, after_id, status = match.groups()
        operation = {"A": "add", "M": "modify", "D": "delete"}[status]
        canonical_path = _canonical_repo_path(path)
        folded = canonical_path.casefold()
        if folded in seen_paths:
            raise CommitBrokerError("duplicate or case-colliding staged path")
        seen_paths.add(folded)
        entries.append({
            "path": canonical_path,
            "operation": operation,
            **_staged_object(repo, before_mode, before_id, "before"),
            **_staged_object(repo, after_mode, after_id, "after"),
        })
    if not entries:
        raise CommitBrokerError("sealed diff cannot be empty")
    value = {
        "schema_version": "2.0",
        "base_commit": base,
        "entries": sorted(entries, key=lambda row: row["path"]),
    }
    return {**value, "manifest_hash": digest(value)}


def staged_manifest(repo: Path) -> dict[str, Any]:
    base = _git(repo, "rev-parse", "HEAD").decode().strip()
    raw = _git(
        repo, "diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev", "HEAD",
    )
    return _manifest_from_raw(repo, base, raw)


def _tree_manifest(repo: Path, base: str, treeish: str) -> dict[str, Any]:
    raw = _git(
        repo, "diff-tree", "-r", "--no-commit-id", "--raw", "-z", "--no-renames",
        "--no-abbrev", base, treeish,
    )
    return _manifest_from_raw(repo, base, raw)


def _authorized_tree(repo: Path, sealed_diff: dict[str, Any]) -> str:
    with tempfile.TemporaryDirectory(prefix="legal-harness-commit-index-") as temporary:
        index_path = Path(temporary) / "index"
        index_environment = {"GIT_INDEX_FILE": str(index_path)}
        _git(
            repo, "read-tree", sealed_diff["base_commit"],
            extra_environment=index_environment,
        )
        for row in sealed_diff["entries"]:
            path = _canonical_repo_path(row["path"])
            mode = row["after_git_mode"]
            object_id = row["after_blob_oid"]
            if mode is None:
                _git(
                    repo, "update-index", "--force-remove", "--", path,
                    extra_environment=index_environment,
                )
            else:
                if mode not in REGULAR_FILE_MODES or GIT_OBJECT_ID.fullmatch(str(object_id)) is None:
                    raise CommitBrokerError("sealed diff contains an invalid target object")
                _git(
                    repo, "update-index", "--add", "--cacheinfo", mode, str(object_id), path,
                    extra_environment=index_environment,
                )
        tree = _git(
            repo, "write-tree", extra_environment=index_environment,
        ).decode().strip()
    if GIT_OBJECT_ID.fullmatch(tree) is None:
        raise CommitBrokerError("authorized tree object invalid")
    if _tree_manifest(repo, sealed_diff["base_commit"], tree) != sealed_diff:
        raise CommitBrokerError("authorized tree does not equal sealed diff")
    return tree


def _authorization_time(value: object, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as error:
        raise CommitBrokerError(f"implementation authorization {field} invalid") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CommitBrokerError(f"implementation authorization {field} must be timezone-aware")
    return parsed


def _verify_authorization(
    payload: dict[str, Any], signature: str, host_key: bytes, sealed_diff: dict[str, Any],
    expected_subject: str,
) -> None:
    _require_host_key(host_key)
    if not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{64}", signature) is None:
        raise CommitBrokerError("host-sealed implementation authorization invalid")
    if not hmac.compare_digest(seal_authorization(payload, host_key), signature):
        raise CommitBrokerError("host-sealed implementation authorization invalid")
    if not isinstance(payload, dict) or set(payload) != AUTHORIZATION_FIELDS:
        raise CommitBrokerError("implementation authorization contract fields are not closed")
    if payload.get("schema_version") != "1.0" or payload.get("authorization_kind") != "implementation":
        raise CommitBrokerError("implementation authorization invalid")
    if not isinstance(payload.get("authorization_id"), str) or not payload["authorization_id"]:
        raise CommitBrokerError("implementation authorization id invalid")
    if re.fullmatch(r"[0-9a-f]{64}", str(payload.get("user_message_hash", ""))) is None:
        raise CommitBrokerError("implementation authorization user message hash invalid")
    if re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(payload.get("nonce", ""))) is None:
        raise CommitBrokerError("implementation authorization nonce invalid")
    if (
        payload.get("status") != "ISSUED"
        or payload.get("single_use") is not True
        or payload.get("revoked_at") != "unknown"
    ):
        raise CommitBrokerError("implementation authorization is not issued and single-use")
    if payload.get("subject_ref") != expected_subject:
        raise CommitBrokerError("authorization does not bind repository, branch, ledger and sealed diff")
    if payload.get("allowed_operations") != ["commit"]:
        raise CommitBrokerError("authorization operation scope invalid")
    allowed_paths = payload.get("allowed_paths")
    if not isinstance(allowed_paths, list) or not allowed_paths:
        raise CommitBrokerError("authorization path scope invalid")
    normalized = [_canonical_repo_path(value) for value in allowed_paths]
    if len(normalized) != len(set(normalized)) or len(normalized) != len(set(value.casefold() for value in normalized)):
        raise CommitBrokerError("authorization path scope invalid")
    entries = sealed_diff.get("entries")
    if not isinstance(entries, list) or any(
        not isinstance(row, dict) or row.get("path") not in set(normalized) for row in entries
    ):
        raise CommitBrokerError("staged path outside authorization")
    now = datetime.now(timezone.utc)
    issued = _authorization_time(payload.get("issued_at"), "issued_at")
    expires = _authorization_time(payload.get("expires_at"), "expires_at")
    if issued >= expires or not issued <= now < expires:
        raise CommitBrokerError("implementation authorization outside validity window")


def _seal_ledger(payload: dict[str, Any], host_key: bytes) -> str:
    _require_host_key(host_key)
    return hmac.new(host_key, canonical(payload), hashlib.sha256).hexdigest()


def _validate_receipt(value: object, host_key: bytes) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != RECEIPT_FIELDS:
        raise CommitBrokerError("commit ledger receipt invalid")
    signature = value.get("broker_signature")
    unsigned = {key: item for key, item in value.items() if key != "broker_signature"}
    if (
        not isinstance(signature, str)
        or re.fullmatch(r"[0-9a-f]{64}", signature) is None
        or not hmac.compare_digest(
            hmac.new(host_key, canonical(unsigned), hashlib.sha256).hexdigest(), signature,
        )
    ):
        raise CommitBrokerError("commit ledger receipt signature invalid")
    hashes = ("authorization_hash", "sealed_diff_hash")
    object_ids = ("base_commit", "commit_hash", "tree_hash")
    if (
        value.get("schema_version") != "1.0"
        or value.get("broker_identity") != "RepositoryCommitBroker/v1"
        or not isinstance(value.get("receipt_id"), str)
        or not value["receipt_id"]
        or not isinstance(value.get("authorization_id"), str)
        or not value["authorization_id"]
        or any(re.fullmatch(r"[0-9a-f]{64}", str(value.get(field, ""))) is None for field in hashes)
        or any(GIT_OBJECT_ID.fullmatch(str(value.get(field, ""))) is None for field in object_ids)
        or re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(value.get("nonce", ""))) is None
    ):
        raise CommitBrokerError("commit ledger receipt invalid")
    _authorization_time(value.get("created_at"), "receipt created_at")
    return value


def _validate_ledger_payload(
    value: object,
    host_key: bytes,
    expected_scope: tuple[Path, str, Path] | None = None,
) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or set(value) != LEDGER_PAYLOAD_FIELDS
        or value.get("schema_version") != "1.0"
        or not isinstance(value.get("repository_root"), str)
        or not Path(value["repository_root"]).is_absolute()
        or not isinstance(value.get("branch_ref"), str)
        or re.fullmatch(r"refs/heads/[A-Za-z0-9._/-]+", value["branch_ref"]) is None
        or ".." in value["branch_ref"]
        or not isinstance(value.get("consumption_ledger"), str)
        or not Path(value["consumption_ledger"]).is_absolute()
        or not isinstance(value.get("consumed_nonces"), list)
        or any(
            not isinstance(nonce, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce) is None
            for nonce in value["consumed_nonces"]
        )
        or len(value["consumed_nonces"]) != len(set(value["consumed_nonces"]))
        or not isinstance(value.get("receipts"), list)
    ):
        raise CommitBrokerError("commit ledger payload invalid")
    receipts = [_validate_receipt(receipt, host_key) for receipt in value["receipts"]]
    if [receipt["nonce"] for receipt in receipts] != value["consumed_nonces"]:
        raise CommitBrokerError("commit ledger nonce receipt mismatch")
    if expected_scope is not None:
        repo, branch, ledger = expected_scope
        if (
            value["repository_root"] != str(repo)
            or value["branch_ref"] != branch
            or value["consumption_ledger"] != str(ledger)
        ):
            raise CommitBrokerError("commit ledger scope does not match repository, branch and path")
    return value


def _read_ledger(path: Path, host_key: bytes, repo: Path, branch: str) -> dict[str, Any]:
    if not path.exists():
        raise CommitBrokerError("commit ledger missing; explicit host bootstrap required")
    try:
        raw = path.read_bytes()
        signed = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CommitBrokerError("commit ledger invalid") from error
    if not isinstance(signed, dict) or set(signed) != LEDGER_FIELDS:
        raise CommitBrokerError("commit ledger invalid")
    try:
        if raw != canonical(signed):
            raise CommitBrokerError("commit ledger must use canonical JSON bytes")
    except (TypeError, ValueError) as error:
        raise CommitBrokerError("commit ledger invalid") from error
    signature = signed["ledger_hmac"]
    payload = {key: value for key, value in signed.items() if key != "ledger_hmac"}
    if (
        not isinstance(signature, str)
        or re.fullmatch(r"[0-9a-f]{64}", signature) is None
        or not hmac.compare_digest(_seal_ledger(payload, host_key), signature)
    ):
        raise CommitBrokerError("commit ledger signature invalid")
    return _validate_ledger_payload(payload, host_key, (repo, branch, path))


def initialize_commit_ledger(repo: Path, path: Path, host_key: bytes) -> None:
    repo, path, branch = _broker_context(repo, path)
    with _exclusive_ledger_lock(path):
        _initialize_commit_ledger_locked(repo, branch, path, host_key)


def _initialize_commit_ledger_locked(
    repo: Path, branch: str, path: Path, host_key: bytes,
) -> None:
    payload = {
        "schema_version": "1.0",
        "repository_root": str(repo),
        "branch_ref": branch,
        "consumption_ledger": str(path),
        "consumed_nonces": [],
        "receipts": [],
    }
    signed = {**payload, "ledger_hmac": _seal_ledger(payload, host_key)}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(canonical(signed))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as error:
        raise CommitBrokerError("commit ledger bootstrap already exists") from error


@contextmanager
def _exclusive_ledger_lock(ledger_path: Path) -> Iterator[None]:
    lock_path = ledger_path.with_name(ledger_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_path.mkdir()
    except FileExistsError as error:
        raise CommitBrokerError("commit ledger operation already in progress or requires crash recovery") from error
    try:
        yield
    finally:
        lock_path.rmdir()


def _write_ledger(
    path: Path, value: dict[str, Any], host_key: bytes, repo: Path, branch: str,
) -> None:
    payload = _validate_ledger_payload(value, host_key, (repo, branch, path))
    signed = {**payload, "ledger_hmac": _seal_ledger(payload, host_key)}
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(canonical(signed))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        Path(temporary_name).unlink(missing_ok=True)


def _broker_context(repo: Path, consumption_ledger: Path) -> tuple[Path, Path, str]:
    repo = repo.resolve()
    if not repo.is_dir():
        raise CommitBrokerError("repository root unavailable")
    top_level = Path(_git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if top_level != repo:
        raise CommitBrokerError("broker requires the exact repository root")
    common_value = _git(repo, "rev-parse", "--git-common-dir").decode().strip()
    common_directory = Path(common_value)
    if not common_directory.is_absolute():
        common_directory = repo / common_directory
    common_directory = common_directory.resolve()
    ledger = consumption_ledger.resolve()
    if (
        ledger == repo
        or repo in ledger.parents
        or ledger == common_directory
        or common_directory in ledger.parents
    ):
        raise CommitBrokerError("commit ledger must remain outside repository and Git metadata")
    branch = _git(repo, "symbolic-ref", "--quiet", "HEAD").decode().strip()
    if re.fullmatch(r"refs/heads/[A-Za-z0-9._/-]+", branch) is None or ".." in branch:
        raise CommitBrokerError("broker requires a valid attached local branch")
    return repo, ledger, branch


def _authorization_subject(repo: Path, branch: str, ledger: Path, sealed_diff: dict[str, Any]) -> str:
    manifest_hash = sealed_diff.get("manifest_hash")
    if not isinstance(manifest_hash, str) or re.fullmatch(r"[0-9a-f]{64}", manifest_hash) is None:
        raise CommitBrokerError("sealed diff manifest hash invalid")
    return digest({
        "schema_version": "1.0",
        "repository_root": str(repo),
        "branch_ref": branch,
        "consumption_ledger": str(ledger),
        "sealed_diff_hash": manifest_hash,
    })


def commit_authorization_subject(
    repo: Path, sealed_diff: dict[str, Any], consumption_ledger: Path,
) -> str:
    repo, ledger, branch = _broker_context(repo, consumption_ledger)
    return _authorization_subject(repo, branch, ledger, sealed_diff)


def commit(repo: Path, authorization: dict[str, Any], authorization_signature: str, host_key: bytes,
           sealed_diff: dict[str, Any], message: str, consumption_ledger: Path) -> dict[str, Any]:
    if not isinstance(message, str) or not message.strip():
        raise CommitBrokerError("commit message required")
    _require_host_key(host_key)
    repo, consumption_ledger, branch = _broker_context(repo, consumption_ledger)
    expected_subject = _authorization_subject(repo, branch, consumption_ledger, sealed_diff)
    _verify_authorization(
        authorization, authorization_signature, host_key, sealed_diff, expected_subject,
    )
    with _exclusive_ledger_lock(consumption_ledger):
        return _commit_locked(
            repo, branch, authorization, host_key, sealed_diff, message, consumption_ledger,
        )


def _commit_locked(
    repo: Path,
    branch: str,
    authorization: dict[str, Any],
    host_key: bytes,
    sealed_diff: dict[str, Any],
    message: str,
    consumption_ledger: Path,
) -> dict[str, Any]:
    current = staged_manifest(repo)
    if current != sealed_diff:
        raise CommitBrokerError("staged bytes do not equal sealed diff")
    ledger = _read_ledger(consumption_ledger, host_key, repo, branch)
    nonce = authorization["nonce"]
    if nonce in ledger["consumed_nonces"]:
        raise CommitBrokerError("authorization replay")
    before = _git(repo, "rev-parse", "HEAD").decode().strip()
    if before != sealed_diff["base_commit"]:
        raise CommitBrokerError("base ref drift")
    tree = _authorized_tree(repo, sealed_diff)
    created_at = datetime.now(timezone.utc).isoformat()
    identity_environment = {
        "GIT_AUTHOR_NAME": "Legal Harness RepositoryCommitBroker",
        "GIT_AUTHOR_EMAIL": "repository-commit-broker@example.invalid",
        "GIT_AUTHOR_DATE": created_at,
        "GIT_COMMITTER_NAME": "Legal Harness RepositoryCommitBroker",
        "GIT_COMMITTER_EMAIL": "repository-commit-broker@example.invalid",
        "GIT_COMMITTER_DATE": created_at,
    }
    after = _git(
        repo, "commit-tree", tree, "-p", before,
        input_bytes=(message.rstrip("\n") + "\n").encode("utf-8"),
        extra_environment=identity_environment,
    ).decode().strip()
    if GIT_OBJECT_ID.fullmatch(after) is None:
        raise CommitBrokerError("broker commit object invalid")
    receipt = {
        "schema_version": "1.0", "receipt_id": f"commit-{after[:16]}",
        "broker_identity": "RepositoryCommitBroker/v1",
        "authorization_id": authorization["authorization_id"],
        "authorization_hash": digest(authorization),
        "sealed_diff_hash": sealed_diff["manifest_hash"], "base_commit": before,
        "commit_hash": after, "tree_hash": tree, "nonce": nonce,
        "created_at": created_at,
    }
    receipt["broker_signature"] = hmac.new(
        host_key, canonical(receipt), hashlib.sha256,
    ).hexdigest()
    ledger["consumed_nonces"].append(nonce)
    ledger["receipts"].append(receipt)
    ref_updated = False
    try:
        _git(repo, "update-ref", branch, after, before)
        ref_updated = True
        actual_head = _git(repo, "rev-parse", "HEAD").decode().strip()
        actual_tree = _git(repo, "rev-parse", f"{after}^{{tree}}").decode().strip()
        parent_row = _git(repo, "rev-list", "--parents", "-n", "1", after).decode().strip().split()
        if (
            actual_head != after
            or actual_tree != tree
            or parent_row != [after, before]
            or _tree_manifest(repo, before, after) != sealed_diff
        ):
            raise CommitBrokerError("created commit does not equal sealed diff")
        _write_ledger(consumption_ledger, ledger, host_key, repo, branch)
    except BaseException as error:
        if ref_updated:
            try:
                _git(repo, "update-ref", branch, before, after)
            except CommitBrokerError as rollback_error:
                raise CommitBrokerError("commit failed and branch rollback failed") from rollback_error
        raise error
    return receipt
