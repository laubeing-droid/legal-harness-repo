#!/usr/bin/env python3
"""Privileged broker-side installer core; never edits WorkBuddy registries."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from production_release import ReleaseError, _validate_package_path, canonical, sha256, verify

MAX_FILES = 5000
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
GENESIS_ENVELOPE_HASH = "0" * 64
LEDGER_PAYLOAD_FIELDS = {"schema_version", "minimum_runtime_epoch", "consumed_nonces", "events"}
LEDGER_FIELDS = {*LEDGER_PAYLOAD_FIELDS, "ledger_hmac"}
INSTALL_EVENT_FIELDS = {
    "operation", "release_epoch", "previous_release_envelope_hash", "envelope_sha256",
    "package_sha256", "installed_tree_sha256", "authorization_id", "nonce", "recorded_at",
}
UNINSTALL_EVENT_FIELDS = {
    "operation", "target", "state_preserved", "authorization_id", "nonce", "recorded_at",
}
ANCHOR_PAYLOAD_FIELDS = {
    "schema_version", "target_path_sha256", "ledger_path_sha256", "sequence",
    "highest_release_epoch", "envelope_sha256", "installed_tree_sha256", "previous_anchor_sha256",
}
ANCHOR_FIELDS = {*ANCHOR_PAYLOAD_FIELDS, "anchor_hmac"}


class InstallationError(RuntimeError):
    pass


def seal_authorization(payload: dict[str, Any], host_key: bytes) -> str:
    return hmac.new(host_key, canonical(payload), hashlib.sha256).hexdigest()


AUTHORIZATION_FIELDS = {
    "schema_version", "authorization_id", "authorization_kind", "subject_ref", "user_message_hash",
    "nonce", "issued_at", "expires_at", "single_use", "allowed_paths", "allowed_operations",
    "revoked_at", "status",
}


def _authorization_time(value: object, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise InstallationError(f"authorization {field} invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InstallationError(f"authorization {field} must be timezone-aware")
    return parsed


def _verify_authorization(
    payload: dict[str, Any],
    signature: str,
    host_key: bytes,
    operation: str,
    subject: str,
    allowed_paths: list[str],
) -> None:
    if len(host_key) < 32:
        raise InstallationError("host authorization key too short")
    if not hmac.compare_digest(seal_authorization(payload, host_key), signature):
        raise InstallationError("host-sealed authorization invalid")
    if set(payload) != AUTHORIZATION_FIELDS:
        raise InstallationError("authorization contract fields are not closed")
    if payload.get("schema_version") != "1.0" or payload.get("authorization_kind") != "installation":
        raise InstallationError("authorization contract invalid")
    if not isinstance(payload.get("authorization_id"), str) or not payload["authorization_id"]:
        raise InstallationError("authorization id invalid")
    if not re.fullmatch(r"[0-9a-f]{64}", str(payload.get("user_message_hash", ""))):
        raise InstallationError("authorization user message hash invalid")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(payload.get("nonce", ""))):
        raise InstallationError("authorization nonce invalid")
    if payload.get("status") != "ISSUED" or payload.get("single_use") is not True or payload.get("revoked_at") != "unknown":
        raise InstallationError("authorization is not an issued single-use installation authorization")
    if payload.get("subject_ref") != subject:
        raise InstallationError("authorization scope mismatch")
    if payload.get("allowed_operations") != [operation] or payload.get("allowed_paths") != allowed_paths:
        raise InstallationError("authorization operation or path scope mismatch")
    now = datetime.now(timezone.utc)
    issued = _authorization_time(payload.get("issued_at"), "issued_at")
    expires = _authorization_time(payload.get("expires_at"), "expires_at")
    if issued >= expires or not issued <= now < expires:
        raise InstallationError("authorization outside validity window")


def _seal_ledger(payload: dict[str, Any], host_key: bytes) -> str:
    if len(host_key) < 32:
        raise InstallationError("host authorization key too short")
    return hmac.new(host_key, canonical(payload), hashlib.sha256).hexdigest()


def _seal_anchor(payload: dict[str, Any], host_key: bytes) -> str:
    if len(host_key) < 32:
        raise InstallationError("host authorization key too short")
    return hmac.new(host_key, b"legal-harness-install-anchor-v1\0" + canonical(payload), hashlib.sha256).hexdigest()


def _validate_ledger_payload(value: object) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or set(value) != LEDGER_PAYLOAD_FIELDS
        or value.get("schema_version") != "1.0"
        or isinstance(value.get("minimum_runtime_epoch"), bool)
        or not isinstance(value.get("minimum_runtime_epoch"), int)
        or value["minimum_runtime_epoch"] < 0
        or not isinstance(value.get("consumed_nonces"), list)
        or len(value["consumed_nonces"]) != len(set(value["consumed_nonces"]))
        or any(
            not isinstance(nonce, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{16,128}", nonce) is None
            for nonce in value["consumed_nonces"]
        )
        or not isinstance(value.get("events"), list)
        or any(not isinstance(event, dict) for event in value["events"])
    ):
        raise InstallationError("install ledger payload invalid")
    expected_nonces: list[str] = []
    latest_epoch = 0
    latest_envelope = GENESIS_ENVELOPE_HASH
    installed = False
    for event in value["events"]:
        operation = event.get("operation")
        if operation == "install":
            if (
                set(event) != INSTALL_EVENT_FIELDS
                or isinstance(event.get("release_epoch"), bool)
                or not isinstance(event.get("release_epoch"), int)
                or event["release_epoch"] <= latest_epoch
                or event.get("previous_release_envelope_hash") != latest_envelope
                or any(
                    re.fullmatch(r"[0-9a-f]{64}", str(event.get(field, ""))) is None
                    for field in ("envelope_sha256", "package_sha256", "installed_tree_sha256")
                )
            ):
                raise InstallationError("install ledger event chain invalid")
            latest_epoch = event["release_epoch"]
            latest_envelope = event["envelope_sha256"]
            installed = True
        elif operation == "uninstall":
            if (
                set(event) != UNINSTALL_EVENT_FIELDS
                or not installed
                or event.get("state_preserved") is not True
                or not isinstance(event.get("target"), str)
                or not Path(event["target"]).is_absolute()
            ):
                raise InstallationError("uninstall ledger event invalid")
            installed = False
        else:
            raise InstallationError("install ledger event operation invalid")
        if (
            not isinstance(event.get("authorization_id"), str)
            or not event["authorization_id"]
            or not isinstance(event.get("nonce"), str)
            or re.fullmatch(r"[A-Za-z0-9_-]{16,128}", event["nonce"]) is None
        ):
            raise InstallationError("install ledger event authorization invalid")
        _authorization_time(event.get("recorded_at"), "ledger recorded_at")
        expected_nonces.append(event["nonce"])
    if value["consumed_nonces"] != expected_nonces or value["minimum_runtime_epoch"] != latest_epoch:
        raise InstallationError("install ledger event summary mismatch")
    return value


def _ledger_installed(value: dict[str, Any]) -> bool:
    return bool(value["events"] and value["events"][-1]["operation"] == "install")


def _latest_install_event(value: dict[str, Any]) -> dict[str, Any] | None:
    return next(
        (event for event in reversed(value["events"]) if event["operation"] == "install"),
        None,
    )


def _read_ledger(path: Path, host_key: bytes) -> dict[str, Any]:
    if not path.exists():
        raise InstallationError("install ledger missing; explicit host bootstrap required")
    try:
        raw = path.read_bytes()
        signed = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallationError("install ledger invalid") from exc
    if not isinstance(signed, dict) or set(signed) != LEDGER_FIELDS:
        raise InstallationError("install ledger invalid")
    try:
        if raw != canonical(signed):
            raise InstallationError("install ledger must use canonical JSON bytes")
    except (TypeError, ValueError) as exc:
        raise InstallationError("install ledger invalid") from exc
    signature = signed["ledger_hmac"]
    payload = {key: value for key, value in signed.items() if key != "ledger_hmac"}
    if (
        not isinstance(signature, str)
        or re.fullmatch(r"[0-9a-f]{64}", signature) is None
        or not hmac.compare_digest(_seal_ledger(payload, host_key), signature)
    ):
        raise InstallationError("install ledger signature invalid")
    return _validate_ledger_payload(payload)


def initialize_ledger(target: Path, path: Path, host_key: bytes) -> None:
    target, path = _resolved_install_paths(target, path)
    with _exclusive_operation_lock(target, path):
        anchor_path = _anchor_path(path)
        if anchor_path.exists():
            raise InstallationError("install anchor bootstrap already exists")
        _initialize_ledger_locked(path, host_key)
        try:
            _initialize_anchor_locked(target, path, anchor_path, host_key)
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def _initialize_ledger_locked(path: Path, host_key: bytes) -> None:
    payload = {
        "schema_version": "1.0",
        "minimum_runtime_epoch": 0,
        "consumed_nonces": [],
        "events": [],
    }
    signed = {**payload, "ledger_hmac": _seal_ledger(payload, host_key)}
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(canonical(signed))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise InstallationError("install ledger bootstrap already exists") from exc


def _anchor_path(ledger_path: Path) -> Path:
    return ledger_path.resolve().with_name(ledger_path.name + ".anchor")


def _anchor_payload(
    target: Path, ledger_path: Path, ledger: dict[str, Any], previous_anchor_sha256: str,
) -> dict[str, Any]:
    latest = _latest_install_event(ledger)
    installed = _ledger_installed(ledger)
    return {
        "schema_version": "1.0",
        "target_path_sha256": sha256(str(target.resolve()).encode("utf-8")),
        "ledger_path_sha256": sha256(str(ledger_path.resolve()).encode("utf-8")),
        "sequence": len(ledger["events"]),
        "highest_release_epoch": int(ledger["minimum_runtime_epoch"]),
        "envelope_sha256": latest["envelope_sha256"] if latest else GENESIS_ENVELOPE_HASH,
        "installed_tree_sha256": latest["installed_tree_sha256"] if latest and installed else GENESIS_ENVELOPE_HASH,
        "previous_anchor_sha256": previous_anchor_sha256,
    }


def _validate_anchor_payload(value: object) -> dict[str, Any]:
    if (
        not isinstance(value, dict) or set(value) != ANCHOR_PAYLOAD_FIELDS
        or value.get("schema_version") != "1.0"
        or any(re.fullmatch(r"[0-9a-f]{64}", str(value.get(field, ""))) is None for field in (
            "target_path_sha256", "ledger_path_sha256", "envelope_sha256",
            "installed_tree_sha256", "previous_anchor_sha256",
        ))
        or isinstance(value.get("sequence"), bool) or not isinstance(value.get("sequence"), int)
        or value["sequence"] < 0
        or isinstance(value.get("highest_release_epoch"), bool)
        or not isinstance(value.get("highest_release_epoch"), int)
        or value["highest_release_epoch"] < 0
    ):
        raise InstallationError("install anchor payload invalid")
    return value


def _initialize_anchor_locked(
    target: Path, ledger_path: Path, anchor_path: Path, host_key: bytes,
) -> None:
    payload = _anchor_payload(target, ledger_path, {
        "minimum_runtime_epoch": 0, "events": [],
    }, GENESIS_ENVELOPE_HASH)
    signed = {**payload, "anchor_hmac": _seal_anchor(payload, host_key)}
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with anchor_path.open("xb") as stream:
            stream.write(canonical(signed)); stream.flush(); os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise InstallationError("install anchor bootstrap already exists") from exc


def _read_anchor(path: Path, host_key: bytes) -> tuple[dict[str, Any], str]:
    if not path.is_file():
        raise InstallationError("install anchor missing; explicit host recovery required")
    try:
        raw = path.read_bytes()
        signed = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallationError("install anchor invalid") from exc
    if not isinstance(signed, dict) or set(signed) != ANCHOR_FIELDS or raw != canonical(signed):
        raise InstallationError("install anchor invalid or non-canonical")
    signature = signed["anchor_hmac"]
    payload = {key: value for key, value in signed.items() if key != "anchor_hmac"}
    if (
        not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{64}", signature) is None
        or not hmac.compare_digest(_seal_anchor(payload, host_key), signature)
    ):
        raise InstallationError("install anchor signature invalid")
    return _validate_anchor_payload(payload), sha256(raw)


def _write_anchor(path: Path, value: dict[str, Any], host_key: bytes) -> None:
    payload = _validate_anchor_payload(value)
    signed = {**payload, "anchor_hmac": _seal_anchor(payload, host_key)}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(signed)); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


@contextmanager
def _exclusive_operation_lock(target: Path, ledger_path: Path) -> Iterator[None]:
    lock_paths = sorted(
        {
            target.with_name(target.name + ".broker-lock"),
            ledger_path.with_name(ledger_path.name + ".lock"),
        },
        key=lambda path: str(path).casefold(),
    )
    acquired: list[Path] = []
    try:
        for lock_path in lock_paths:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                lock_path.mkdir()
            except FileExistsError as exc:
                raise InstallationError("install operation already in progress or requires crash recovery") from exc
            acquired.append(lock_path)
        yield
    finally:
        for lock_path in reversed(acquired):
            lock_path.rmdir()


def _resolved_install_paths(target: Path, ledger_path: Path) -> tuple[Path, Path]:
    target = target.resolve()
    ledger_path = ledger_path.resolve()
    if target.name != "legal-harness" or target == Path(target.anchor) or target == Path.home().resolve():
        raise InstallationError("install target must be an explicit legal-harness directory")
    if ledger_path == target or target in ledger_path.parents:
        raise InstallationError("install ledger must remain outside install target")
    transaction_paths = (
        target.with_name(target.name + ".previous"),
        target.with_name(target.name + ".uninstalling"),
        target.with_name(target.name + ".broker-lock"),
    )
    if any(ledger_path == path or path in ledger_path.parents for path in transaction_paths):
        raise InstallationError("install ledger must remain outside install transaction paths")
    return target, ledger_path


def _write_ledger(path: Path, value: dict[str, Any], host_key: bytes) -> None:
    payload = _validate_ledger_payload(value)
    signed = {**payload, "ledger_hmac": _seal_ledger(payload, host_key)}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(signed)); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _installed_tree_hash(target: Path) -> str:
    rows = [
        {"path": path.relative_to(target).as_posix(), "sha256": sha256(path.read_bytes())}
        for path in sorted(target.rglob("*")) if path.is_file()
    ]
    return sha256(canonical(rows))


def _verify_install_state(
    target: Path, ledger_path: Path, ledger: dict[str, Any], anchor: dict[str, Any],
) -> None:
    expected = _anchor_payload(target, ledger_path, ledger, anchor["previous_anchor_sha256"])
    for field in ANCHOR_PAYLOAD_FIELDS - {"previous_anchor_sha256"}:
        if anchor[field] != expected[field]:
            raise InstallationError("install anchor and ledger state disagree")
    if _ledger_installed(ledger) and _installed_tree_hash(target) != anchor["installed_tree_sha256"]:
        raise InstallationError("install target and anchor tree disagree")


def _safe_extract(package: bytes, target: Path) -> str:
    total = 0
    seen_paths: set[str] = set()
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise InstallationError("package file count limit exceeded")
        for member in members:
            try:
                _validate_package_path(member.filename)
            except ReleaseError as exc:
                raise InstallationError(f"unsafe archive member: {member.filename}") from exc
            folded = member.filename.casefold()
            if folded in seen_paths:
                raise InstallationError(f"case-insensitive archive member collision: {member.filename}")
            seen_paths.add(folded)
            pure = PurePosixPath(member.filename)
            if pure.is_absolute() or ".." in pure.parts or "\\" in member.filename or member.is_dir():
                raise InstallationError(f"unsafe archive member: {member.filename}")
            if member.file_size > MAX_MEMBER_BYTES or (member.compress_size == 0 and member.file_size > 0):
                raise InstallationError("archive member limit exceeded")
            total += member.file_size
            if total > MAX_TOTAL_BYTES:
                raise InstallationError("package expansion limit exceeded")
            destination = target.joinpath(*pure.parts).resolve()
            if target != destination and target not in destination.parents:
                raise InstallationError(f"archive member escapes install target: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(archive.read(member))
    rows = json.loads((target / "SHA256SUMS.json").read_bytes())["files"]
    for row in rows:
        path = target.joinpath(*PurePosixPath(row["path"]).parts).resolve()
        if target != path and target not in path.parents:
            raise InstallationError(f"installed tree path escapes target: {row['path']}")
        if not path.is_file() or sha256(path.read_bytes()) != row["sha256"]:
            raise InstallationError(f"installed tree digest mismatch: {row['path']}")
    return _installed_tree_hash(target)


def install(envelope_path: Path, trust_key_path: Path, target: Path, ledger_path: Path,
            authorization: dict[str, Any], authorization_signature: str, host_key: bytes,
            revoked_key_ids: set[str] | None = None) -> dict[str, Any]:
    envelope = verify(envelope_path, trust_key_path, revoked_key_ids)
    target, ledger_path = _resolved_install_paths(target, ledger_path)
    _verify_authorization(
        authorization, authorization_signature, host_key, "install", envelope["package_sha256"],
        [str(target), str(ledger_path)],
    )
    with _exclusive_operation_lock(target, ledger_path):
        return _install_locked(envelope_path, envelope, target, ledger_path, authorization, host_key)


def _install_locked(
    envelope_path: Path,
    envelope: dict[str, Any],
    target: Path,
    ledger_path: Path,
    authorization: dict[str, Any],
    host_key: bytes,
) -> dict[str, Any]:
    target_exists = target.exists()
    if target_exists and not target.is_dir():
        raise InstallationError("install target must be a directory")
    if target_exists and not ledger_path.is_file():
        raise InstallationError("install ledger missing for existing target")
    ledger = _read_ledger(ledger_path, host_key)
    if target_exists != _ledger_installed(ledger):
        raise InstallationError("install target and ledger state disagree")
    anchor_path = _anchor_path(ledger_path)
    anchor, anchor_hash = _read_anchor(anchor_path, host_key)
    _verify_install_state(target, ledger_path, ledger, anchor)
    ledger_before = json.loads(canonical(ledger))
    anchor_before = json.loads(canonical(anchor))
    nonce = authorization["nonce"]
    if nonce in ledger["consumed_nonces"]:
        raise InstallationError("authorization replay")
    epoch = int(envelope["release_epoch"])
    previous_install = _latest_install_event(ledger)
    if previous_install is None:
        if envelope["previous_release_envelope_hash"] != GENESIS_ENVELOPE_HASH:
            raise InstallationError("genesis release previous envelope invalid")
    else:
        if epoch <= int(ledger["minimum_runtime_epoch"]):
            raise InstallationError("release downgrade rejected: epoch must strictly increase")
        if envelope["previous_release_envelope_hash"] != previous_install["envelope_sha256"]:
            raise InstallationError("release previous envelope does not match install ledger")
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = target.with_name(target.name + ".previous")
    if backup.exists():
        shutil.rmtree(backup)
    staging = Path(tempfile.mkdtemp(prefix=target.name + ".install-", dir=target.parent))
    promoted = False
    committed = False
    try:
        package = (envelope_path.parent / envelope["package_file"]).read_bytes()
        if sha256(package) != envelope["package_sha256"]:
            raise InstallationError("release package changed after verification")
        installed_tree_hash = _safe_extract(package, staging)
        if target.exists():
            os.replace(target, backup)
        os.replace(staging, target); promoted = True
        ledger["minimum_runtime_epoch"] = max(int(ledger["minimum_runtime_epoch"]), epoch)
        ledger["consumed_nonces"].append(nonce)
        event = {"operation": "install", "release_epoch": epoch, "envelope_sha256": envelope["envelope_sha256"],
                 "previous_release_envelope_hash": envelope["previous_release_envelope_hash"],
                 "package_sha256": envelope["package_sha256"], "installed_tree_sha256": installed_tree_hash,
                 "authorization_id": authorization["authorization_id"], "nonce": nonce,
                 "recorded_at": datetime.now(timezone.utc).isoformat()}
        ledger["events"].append(event); _write_ledger(ledger_path, ledger, host_key)
        _write_anchor(anchor_path, _anchor_payload(target, ledger_path, ledger, anchor_hash), host_key)
        committed = True
    except BaseException:
        if not committed:
            if promoted and target.exists():
                shutil.rmtree(target)
            if backup.exists():
                os.replace(backup, target)
            _write_ledger(ledger_path, ledger_before, host_key)
            _write_anchor(anchor_path, anchor_before, host_key)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    cleanup_pending = False
    if backup.exists():
        try:
            shutil.rmtree(backup)
        except OSError:
            cleanup_pending = True
    return {"schema_version": "1.0", "status": "INSTALLED", "cleanup_pending": cleanup_pending, **event}


def uninstall(target: Path, state_root: Path, ledger_path: Path, authorization: dict[str, Any], signature: str, host_key: bytes) -> dict[str, Any]:
    target, ledger_path = _resolved_install_paths(target, ledger_path)
    state_root = state_root.resolve()
    if state_root == target or target in state_root.parents or state_root in target.parents:
        raise InstallationError("persistent state must remain outside install target")
    _verify_authorization(
        authorization, signature, host_key, "uninstall", sha256(str(target).encode("utf-8")),
        [str(target), str(state_root), str(ledger_path)],
    )
    with _exclusive_operation_lock(target, ledger_path):
        return _uninstall_locked(target, state_root, ledger_path, authorization, host_key)


def _uninstall_locked(
    target: Path,
    state_root: Path,
    ledger_path: Path,
    authorization: dict[str, Any],
    host_key: bytes,
) -> dict[str, Any]:
    if not state_root.is_dir():
        raise InstallationError("persistent state must exist before uninstall")
    if not target.is_dir():
        raise InstallationError("install target must exist before uninstall")
    if not ledger_path.is_file():
        raise InstallationError("install ledger missing for existing target")
    ledger = _read_ledger(ledger_path, host_key)
    if not _ledger_installed(ledger):
        raise InstallationError("install target and ledger state disagree")
    anchor_path = _anchor_path(ledger_path)
    anchor, anchor_hash = _read_anchor(anchor_path, host_key)
    _verify_install_state(target, ledger_path, ledger, anchor)
    ledger_before = json.loads(canonical(ledger))
    anchor_before = json.loads(canonical(anchor))
    if authorization["nonce"] in ledger["consumed_nonces"]:
        raise InstallationError("authorization replay")
    if not state_root.is_dir():
        raise InstallationError("persistent state disappeared before uninstall")
    removal = target.with_name(target.name + ".uninstalling")
    if removal.exists():
        raise InstallationError(f"stale uninstall staging exists: {removal}")
    moved = False
    if target.exists():
        os.replace(target, removal); moved = True
    ledger["consumed_nonces"].append(authorization["nonce"])
    event = {"operation": "uninstall", "target": str(target), "state_preserved": True,
             "authorization_id": authorization["authorization_id"], "nonce": authorization["nonce"],
             "recorded_at": datetime.now(timezone.utc).isoformat()}
    committed = False
    try:
        ledger["events"].append(event); _write_ledger(ledger_path, ledger, host_key)
        _write_anchor(anchor_path, _anchor_payload(target, ledger_path, ledger, anchor_hash), host_key)
        committed = True
        if not state_root.is_dir():
            raise InstallationError("persistent state disappeared during uninstall")
    except BaseException:
        if not committed:
            if moved and removal.exists() and not target.exists():
                os.replace(removal, target)
            _write_ledger(ledger_path, ledger_before, host_key)
            _write_anchor(anchor_path, anchor_before, host_key)
        raise
    cleanup_pending = False
    if removal.exists():
        try:
            shutil.rmtree(removal)
        except OSError:
            cleanup_pending = True
    return {"schema_version": "1.0", "status": "UNINSTALLED", "cleanup_pending": cleanup_pending, **event}


def main() -> int:
    parser = argparse.ArgumentParser(description="Service-side entry; host key must remain outside repository and package.")
    parser.add_argument("--envelope", type=Path, required=True); parser.add_argument("--trust-key", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True); parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--authorization", type=Path, required=True); parser.add_argument("--authorization-signature", required=True)
    parser.add_argument("--host-key", type=Path, required=True)
    args = parser.parse_args()
    receipt = install(args.envelope, args.trust_key, args.target, args.ledger,
                      json.loads(args.authorization.read_bytes()), args.authorization_signature, args.host_key.read_bytes())
    print(canonical(receipt).decode("utf-8"), end=""); return 0


if __name__ == "__main__":
    raise SystemExit(main())
