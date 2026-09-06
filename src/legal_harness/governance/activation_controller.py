#!/usr/bin/env python3
"""One-way activation controller for signed commands and consumed authorizations."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
from contextlib import contextmanager

from ..runtime.protocol import is_sha256_hex as _is_hash, parse_utc, sha256_hex as sha256
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

ROOT = Path(__file__).resolve().parents[3]

COMMAND_FIELDS = frozenset({
    "schema_version", "command_id", "idempotency_key", "cutover_id", "window_id",
    "window_starts_at", "window_expires_at", "release_envelope_hash", "profile_hash",
    "manual_bundle_generation", "manual_bundle_hash",
    "authorization_consumption_ref", "authorization_consumption_hash",
    "expected_installed_tree_sha256", "publisher", "expected_state", "issued_at",
    "publisher_signature",
})
CONSUMPTION_FIELDS = frozenset({
    "schema_version", "receipt_id", "authorization_id", "authorization_hash", "nonce",
    "consumed_at", "consumer", "operation_hash", "status",
})
HOST_RECEIPT_FIELDS = frozenset({
    "schema_version", "status", "command_id", "idempotency_key", "installed_tree_sha256",
    "observed_at",
})
LEDGER_PAYLOAD_FIELDS = frozenset({
    "schema_version", "ledger_id", "ledger_path_hash", "bootstrap_anchor_hash",
    "ledger_sequence",
    "release_envelope_hash", "installed_tree_sha256", "state",
    "consumed_authorization_refs", "consumed_nonces", "commands", "receipts",
    "incident_receipts",
})
LEDGER_FIELDS = frozenset({*LEDGER_PAYLOAD_FIELDS, "ledger_hmac"})
ANCHOR_PAYLOAD_FIELDS = frozenset({
    "schema_version", "ledger_id", "ledger_path_hash", "release_envelope_hash",
    "installed_tree_sha256", "bootstrapped_at",
})
ANCHOR_FIELDS = frozenset({*ANCHOR_PAYLOAD_FIELDS, "anchor_hmac"})
MONOTONIC_ANCHOR_PAYLOAD_FIELDS = frozenset({
    "schema_version", "ledger_id", "ledger_path_hash", "release_envelope_hash",
    "installed_tree_sha256", "ledger_sequence", "ledger_file_hash", "state", "updated_at",
})
MONOTONIC_ANCHOR_FIELDS = frozenset({*MONOTONIC_ANCHOR_PAYLOAD_FIELDS, "anchor_hmac"})
COMMAND_RECORD_FIELDS = frozenset({"command_id", "command_hash", "receipt_id"})
RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "command_id", "command_hash", "idempotency_key",
    "cutover_id", "window_id", "window_starts_at", "window_expires_at",
    "previous_state", "new_state", "release_envelope_hash", "profile_hash",
    "manual_bundle_generation", "manual_bundle_hash", "authorization_consumption_ref",
    "authorization_consumption_hash", "installed_tree_sha256", "publisher",
    "gate_report_hashes", "host_receipt_hash", "observed_at", "controller_signature",
})
OPERATION_FIELDS = (
    "schema_version", "command_id", "idempotency_key", "cutover_id", "window_id",
    "window_starts_at", "window_expires_at", "release_envelope_hash", "profile_hash",
    "manual_bundle_generation", "manual_bundle_hash",
    "expected_installed_tree_sha256", "publisher", "expected_state", "issued_at",
)
GATE_REPORT_MAX_TTL = timedelta(hours=24)
INCIDENT_SIGNAL_MAX_TTL = timedelta(hours=1)
INCIDENT_SIGNAL_FIELDS = frozenset({
    "schema_version", "signal_id", "release_envelope_hash", "installed_tree_sha256",
    "capability", "severity", "evidence_hashes", "observed_at", "expires_at",
    "requested_action", "issuer", "issuer_key_id", "issuer_signature",
})
INCIDENT_RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "signal_id", "signal_hash", "previous_state",
    "new_state", "release_envelope_hash", "installed_tree_sha256", "capability",
    "severity", "evidence_hashes", "requested_action", "issuer", "issuer_key_id",
    "observed_at", "degraded_at", "controller_signature",
})


class ActivationError(RuntimeError):
    pass


class IncidentDegradedError(ActivationError):
    pass


def canonical(value: object) -> bytes:
    # Ledger-format canonical form: identical to runtime.protocol.canonical_json
    # except for the trailing newline. Historical ledgers pin these bytes; the
    # two serializers must never be merged silently.
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def seal(value: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, canonical(value), hashlib.sha256).hexdigest()


def _ledger_paths(ledger_path: Path) -> tuple[Path, Path, Path]:
    ledger = ledger_path.resolve()
    if ledger == Path(ledger.anchor) or ledger == Path.home().resolve() or ledger.name != "activation-ledger.json":
        raise ActivationError("activation ledger path must name an explicit activation-ledger.json")
    return (
        ledger,
        ledger.with_name("activation-bootstrap-anchor.json"),
        ledger.with_name("activation-ledger.lock"),
    )


def _ledger_path_hash(ledger_path: Path) -> str:
    return sha256(str(ledger_path.resolve()).encode("utf-8"))


def _monotonic_anchor_path(ledger_path: Path) -> Path:
    ledger, _anchor, _lock = _ledger_paths(ledger_path)
    return ledger.with_name("activation-monotonic-anchor.json")


@contextmanager
def _exclusive_ledger_lock(ledger_path: Path) -> Iterator[None]:
    ledger, _anchor, lock = _ledger_paths(ledger_path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise ActivationError("activation operation already in progress or requires crash recovery") from error
    try:
        yield
    finally:
        try:
            lock.rmdir()
        except OSError as error:
            raise ActivationError(f"activation lock cleanup failed:{ledger}") from error


def _write_new(path: Path, value: dict[str, Any], *, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as error:
        raise ActivationError(f"{label} bootstrap already exists") from error


def initialize_activation_ledger(
    ledger_path: Path,
    publisher_key: bytes,
    release_envelope_hash: str,
    installed_tree_sha256: str,
) -> dict[str, Any]:
    """Explicitly create a release/tree-scoped ledger and independent deletion anchor."""

    if len(publisher_key) < 32:
        raise ActivationError("activation publisher verification key too short")
    if not _is_hash(release_envelope_hash) or not _is_hash(installed_tree_sha256):
        raise ActivationError("activation ledger bootstrap scope invalid")
    ledger, anchor_path, _lock = _ledger_paths(ledger_path)
    monotonic_anchor_path = _monotonic_anchor_path(ledger)
    with _exclusive_ledger_lock(ledger):
        if ledger.exists() or anchor_path.exists() or monotonic_anchor_path.exists():
            raise ActivationError("activation ledger bootstrap already exists")
        path_hash = _ledger_path_hash(ledger)
        ledger_id = f"activation-ledger-{path_hash[:24]}"
        anchor_payload = {
            "schema_version": "1.0", "ledger_id": ledger_id,
            "ledger_path_hash": path_hash, "release_envelope_hash": release_envelope_hash,
            "installed_tree_sha256": installed_tree_sha256,
            "bootstrapped_at": datetime.now(timezone.utc).isoformat(),
        }
        anchor = {**anchor_payload, "anchor_hmac": seal(anchor_payload, publisher_key)}
        _write_new(anchor_path, anchor, label="activation anchor")
        payload = {
            "schema_version": "1.0", "ledger_id": ledger_id,
            "ledger_path_hash": path_hash,
            "bootstrap_anchor_hash": sha256(canonical(anchor)),
            "ledger_sequence": 0,
            "release_envelope_hash": release_envelope_hash,
            "installed_tree_sha256": installed_tree_sha256,
            "state": "ACTIVATION_READY", "consumed_authorization_refs": [],
            "consumed_nonces": [], "commands": {}, "receipts": [], "incident_receipts": [],
        }
        signed = {**payload, "ledger_hmac": seal(payload, publisher_key)}
        try:
            _write_new(ledger, signed, label="activation ledger")
            monotonic_payload = {
                "schema_version": "1.0", "ledger_id": ledger_id,
                "ledger_path_hash": path_hash, "release_envelope_hash": release_envelope_hash,
                "installed_tree_sha256": installed_tree_sha256, "ledger_sequence": 0,
                "ledger_file_hash": sha256(canonical(signed)), "state": "ACTIVATION_READY",
                "updated_at": anchor_payload["bootstrapped_at"],
            }
            _write_new(
                monotonic_anchor_path,
                {**monotonic_payload, "anchor_hmac": seal(monotonic_payload, publisher_key)},
                label="activation monotonic anchor",
            )
        except BaseException:
            # The anchor intentionally remains: a crash or partial bootstrap must require manual recovery.
            raise
    return signed


def _datetime(value: object, field: str) -> datetime:
    try:
        parsed = parse_utc(value)
    except ValueError as exc:
        raise ActivationError(f"{field} invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ActivationError(f"{field} must be timezone-aware")
    return parsed




def gate_registry(registry_path: Path | None = None) -> dict[str, str]:
    text = (registry_path or ROOT / "rules/production-gates.yaml").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    row_pattern = re.compile(
        r"- \{id: ([^,}\s]+), phase: ([^,}\s]+), skip_allowed: (true|false), owner: ([^,}\s]+)\}"
    )
    rows = [row_pattern.fullmatch(line) for line in lines[2:]] if lines[:2] == ['schema_version: "1.0"', "gates:"] else []
    parsed = [match.groups() for match in rows if match is not None]
    ids = [gate_id for gate_id, _, _, _ in parsed]
    if (
        len(lines) != 24
        or len(rows) != 22
        or any(match is None for match in rows)
        or len(ids) != 22
        or len(ids) != len(set(ids))
        or any(phase != "PRE_LIVE" or skip != "false" or not owner for _, phase, skip, owner in parsed)
    ):
        raise ActivationError("production gate registry invalid")
    return {gate_id: owner for gate_id, _, _, owner in parsed}


def gate_ids(registry_path: Path | None = None) -> list[str]:
    return list(gate_registry(registry_path))


def validate_owner_verification_keys(
    owner_keys: dict[str, tuple[str, bytes]], expected_owners: set[str],
) -> dict[str, tuple[str, bytes]]:
    if not isinstance(owner_keys, dict) or set(owner_keys) != expected_owners:
        raise ActivationError("verification key owner set invalid")
    key_ids: list[str] = []
    fingerprints: list[str] = []
    for owner in sorted(expected_owners):
        entry = owner_keys.get(owner)
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise ActivationError("verification key registry entry invalid")
        key_id, key = entry
        if (
            not isinstance(key_id, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,127}", key_id) is None
            or not isinstance(key, bytes)
            or len(key) < 32
        ):
            raise ActivationError("verification key identity invalid")
        key_ids.append(key_id)
        fingerprints.append(sha256(key))
    if len(key_ids) != len(set(key_ids)) or len(fingerprints) != len(set(fingerprints)):
        raise ActivationError("verification keys must be independent across owners")
    return dict(owner_keys)


def signed_gate_report(
    gate_id: str,
    phase: str,
    envelope_hash: str,
    evidence_hashes: list[str],
    evaluator_owner: str,
    evaluator_key_id: str,
    key: bytes,
    *,
    evaluated_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    observed = evaluated_at or datetime.now(timezone.utc)
    expiry = expires_at or observed + timedelta(minutes=10)
    unsigned = {
        "schema_version": "1.0", "gate_id": gate_id, "phase": phase, "status": "PASS",
        "skip_allowed": False, "release_envelope_hash": envelope_hash,
        "evaluator_owner": evaluator_owner, "evaluator_key_id": evaluator_key_id,
        "evidence_hashes": evidence_hashes, "evaluated_at": observed.isoformat(),
        "expires_at": expiry.isoformat(),
    }
    return {**unsigned, "evaluator_signature": seal(unsigned, key)}


def signed_incident_signal(
    signal_id: str,
    release_envelope_hash: str,
    installed_tree_sha256: str,
    capability: str,
    severity: str,
    evidence_hashes: list[str],
    incident_authority_key: bytes,
    *,
    observed_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    observed = observed_at or datetime.now(timezone.utc)
    expiry = expires_at or observed + timedelta(minutes=10)
    unsigned = {
        "schema_version": "1.0", "signal_id": signal_id,
        "release_envelope_hash": release_envelope_hash,
        "installed_tree_sha256": installed_tree_sha256,
        "capability": capability, "severity": severity,
        "evidence_hashes": evidence_hashes,
        "observed_at": observed.isoformat(), "expires_at": expiry.isoformat(),
        "requested_action": "STOP_NEW_TASKS", "issuer": "IncidentAuthority/v1",
        "issuer_key_id": sha256(incident_authority_key),
    }
    return {**unsigned, "issuer_signature": seal(unsigned, incident_authority_key)}


def assess_gate_reports(
    reports_root: Path,
    release_envelope_hash: str,
    gate_owner_keys: dict[str, tuple[str, bytes]],
    registry_path: Path | None = None,
    *,
    not_after: datetime | None = None,
) -> dict[str, Any]:
    if not _is_hash(release_envelope_hash):
        raise ActivationError("release envelope hash required")
    expected_gate_owners = gate_registry(registry_path)
    trusted_keys = validate_owner_verification_keys(
        gate_owner_keys, set(expected_gate_owners.values()),
    )
    failures: list[str] = []
    report_hashes: list[str] = []
    now = datetime.now(timezone.utc)
    cutoff = not_after or now
    if cutoff.tzinfo is None or cutoff.utcoffset() is None or cutoff > now:
        raise ActivationError("gate report cutoff invalid")
    phase_times: dict[tuple[str, str], datetime] = {}
    expected_fields = {
        "schema_version", "gate_id", "phase", "status", "skip_allowed",
        "release_envelope_hash", "evaluator_owner", "evaluator_key_id",
        "evidence_hashes", "evaluated_at", "expires_at", "evaluator_signature",
    }
    for phase in ("PRE", "LIVE"):
        for gate_id, expected_owner in expected_gate_owners.items():
            path = reports_root / f"{phase}-{gate_id}.json"
            if not path.is_file():
                failures.append(f"missing:{phase}-{gate_id}")
                continue
            try:
                signed_report = json.loads(path.read_bytes())
                if set(signed_report) != expected_fields:
                    failures.append(f"invalid_contract:{phase}-{gate_id}")
                    continue
                signature = signed_report["evaluator_signature"]
                report = {key: value for key, value in signed_report.items() if key != "evaluator_signature"}
                expected_key_id, verification_key = trusted_keys[expected_owner]
                valid = isinstance(signature, str) and hmac.compare_digest(
                    seal(report, verification_key), signature,
                )
                evidence_hashes = report.get("evidence_hashes")
                if (
                    not valid
                    or report.get("schema_version") != "1.0"
                    or report.get("gate_id") != gate_id
                    or report.get("phase") != phase
                    or report.get("evaluator_owner") != expected_owner
                    or report.get("evaluator_key_id") != expected_key_id
                ):
                    failures.append(f"invalid_signature_or_identity:{phase}-{gate_id}")
                elif report.get("status") != "PASS" or report.get("skip_allowed") is not False:
                    failures.append(f"not_pass:{phase}-{gate_id}")
                elif (
                    report.get("release_envelope_hash") != release_envelope_hash
                    or not isinstance(evidence_hashes, list)
                    or not evidence_hashes
                    or len(evidence_hashes) != len(set(evidence_hashes))
                    or any(not _is_hash(value) for value in evidence_hashes)
                ):
                    failures.append(f"unbound_evidence:{phase}-{gate_id}")
                else:
                    evaluated = _datetime(report.get("evaluated_at"), "gate evaluated_at")
                    expires = _datetime(report.get("expires_at"), "gate expires_at")
                    if (
                        evaluated > now
                        or evaluated > cutoff
                        or not evaluated <= now < expires
                        or expires - evaluated > GATE_REPORT_MAX_TTL
                    ):
                        failures.append(f"invalid_time_window:{phase}-{gate_id}")
                    else:
                        phase_times[(phase, gate_id)] = evaluated
                        report_hashes.append(sha256(path.read_bytes()))
            except (KeyError, TypeError, ValueError, json.JSONDecodeError, ActivationError):
                failures.append(f"invalid_report:{phase}-{gate_id}")
    for gate_id in expected_gate_owners:
        pre = phase_times.get(("PRE", gate_id))
        live = phase_times.get(("LIVE", gate_id))
        if pre is not None and live is not None and pre > live:
            failures.append(f"phase_time_reversed:{gate_id}")
    return {
        "schema_version": "1.0", "status": "BLOCKED" if failures else "ACTIVATION_READY",
        "release_envelope_hash": release_envelope_hash,
        "required_reports": len(expected_gate_owners) * 2,
        "validated_report_hashes": sorted(report_hashes), "block_reasons": failures,
    }


class ActivationController:
    def __init__(
        self,
        gate_owner_keys: dict[str, tuple[str, bytes]] | None,
        publisher_key: bytes,
        authorization_consumption_key: bytes | None = None,
        registry_path: Path | None = None,
        publisher: str = "ReleasePublisher/v1",
        authorization_consumer: str = "ActivationAuthorizationBroker/v1",
    ) -> None:
        if len(publisher_key) < 32 or (
            authorization_consumption_key is not None and len(authorization_consumption_key) < 32
        ):
            raise ActivationError("activation verification key too short")
        if gate_owner_keys is not None:
            if authorization_consumption_key is None:
                raise ActivationError("independent activation authorization verification key required")
            if hmac.compare_digest(sha256(publisher_key), sha256(authorization_consumption_key)):
                raise ActivationError("activation authorization key must be independent from publisher key")
        self.publisher_key = publisher_key
        self.authorization_consumption_key = authorization_consumption_key or publisher_key
        self.publisher = publisher
        self.authorization_consumer = authorization_consumer
        self.registry_path = registry_path
        self.expected_gate_owners = gate_registry(registry_path)
        self.expected_gates = list(self.expected_gate_owners)
        self.gate_owner_keys = None if gate_owner_keys is None else validate_owner_verification_keys(
            gate_owner_keys, set(self.expected_gate_owners.values()),
        )

    def assess(
        self, reports_root: Path, release_envelope_hash: str, *, not_after: datetime | None = None,
    ) -> dict[str, Any]:
        if self.gate_owner_keys is None:
            raise ActivationError("gate owner verification keys required")
        return assess_gate_reports(
            reports_root, release_envelope_hash, self.gate_owner_keys, self.registry_path,
            not_after=not_after,
        )

    def _validate_command(self, command: dict[str, Any]) -> tuple[str, Any, Any]:
        if set(command) != COMMAND_FIELDS or command.get("schema_version") != "1.0":
            raise ActivationError("activation command contract invalid")
        if command.get("expected_state") != "ACTIVATION_READY" or command.get("publisher") != self.publisher:
            raise ActivationError("activation command publisher or state invalid")
        for field in ("command_id", "cutover_id", "window_id", "authorization_consumption_ref"):
            if not isinstance(command.get(field), str) or not command[field]:
                raise ActivationError(f"activation command {field} invalid")
        if re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(command.get("idempotency_key", ""))) is None:
            raise ActivationError("activation command idempotency key invalid")
        for field in (
            "release_envelope_hash", "profile_hash", "manual_bundle_hash", "authorization_consumption_hash",
            "expected_installed_tree_sha256", "publisher_signature",
        ):
            if not _is_hash(command.get(field)):
                raise ActivationError(f"activation command {field} invalid")
        generation = command.get("manual_bundle_generation")
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise ActivationError("activation command manual bundle generation invalid")
        now = datetime.now(timezone.utc)
        window_starts = _datetime(command.get("window_starts_at"), "activation command window_starts_at")
        window_expires = _datetime(command.get("window_expires_at"), "activation command window_expires_at")
        issued_at = _datetime(command.get("issued_at"), "activation command issued_at")
        if not window_starts <= issued_at <= now < window_expires:
            raise ActivationError("activation command outside signed window")
        unsigned = {key: value for key, value in command.items() if key != "publisher_signature"}
        if not hmac.compare_digest(seal(unsigned, self.publisher_key), command["publisher_signature"]):
            raise ActivationError("publisher-signed activation command invalid")
        return sha256(canonical(command)), window_starts, window_expires

    @staticmethod
    def operation_hash(command: dict[str, Any]) -> str:
        return sha256(canonical({field: command[field] for field in OPERATION_FIELDS}))

    def _validate_consumption(
        self,
        consumption: dict[str, Any],
        consumption_signature: str,
        command: dict[str, Any],
        *,
        window_starts: Any,
        window_expires: Any,
    ) -> None:
        if set(consumption) != CONSUMPTION_FIELDS or consumption.get("schema_version") != "1.0":
            raise ActivationError("authorization consumption receipt contract invalid")
        if not isinstance(consumption_signature, str) or not hmac.compare_digest(
            seal(consumption, self.authorization_consumption_key), consumption_signature
        ):
            raise ActivationError("authorization consumption receipt signature invalid")
        if consumption.get("status") != "CONSUMED" or consumption.get("consumer") != self.authorization_consumer:
            raise ActivationError("authorization consumption receipt identity invalid")
        for field in ("receipt_id", "authorization_id"):
            if not isinstance(consumption.get(field), str) or not consumption[field]:
                raise ActivationError(f"authorization consumption {field} invalid")
        if re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(consumption.get("nonce", ""))) is None:
            raise ActivationError("authorization consumption nonce invalid")
        for field in ("authorization_hash", "operation_hash"):
            if not _is_hash(consumption.get(field)):
                raise ActivationError(f"authorization consumption {field} invalid")
        consumed_at = _datetime(consumption.get("consumed_at"), "authorization consumed_at")
        if consumed_at > datetime.now(timezone.utc):
            raise ActivationError("authorization consumption receipt is future-dated")
        if not window_starts <= consumed_at < window_expires:
            raise ActivationError("authorization consumption outside activation window")
        if command["authorization_consumption_ref"] != consumption["receipt_id"]:
            raise ActivationError("activation command consumption reference mismatch")
        if command["authorization_consumption_hash"] != sha256(canonical(consumption)):
            raise ActivationError("activation command consumption hash mismatch")
        if consumption["operation_hash"] != self.operation_hash(command):
            raise ActivationError("authorization consumption operation mismatch")

    @staticmethod
    def _load_signed_ledger_files(
        ledger_path: Path,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], bytes, bytes, Path]:
        """Presence checks plus canonical parse of anchor, ledger and monotonic anchor."""
        ledger_path, anchor_path, _lock = _ledger_paths(ledger_path)
        monotonic_anchor_path = _monotonic_anchor_path(ledger_path)
        if not anchor_path.is_file():
            raise ActivationError("activation bootstrap anchor missing; deletion or explicit bootstrap required")
        if not ledger_path.is_file():
            raise ActivationError("activation ledger missing; deletion detected and explicit recovery required")
        if not monotonic_anchor_path.is_file():
            raise ActivationError("activation monotonic anchor missing; deletion detected and manual recovery required")
        try:
            anchor_raw = anchor_path.read_bytes()
            anchor = json.loads(anchor_raw)
            ledger_raw = ledger_path.read_bytes()
            signed_ledger = json.loads(ledger_raw)
            monotonic_raw = monotonic_anchor_path.read_bytes()
            monotonic_anchor = json.loads(monotonic_raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ActivationError("activation ledger invalid") from exc
        return anchor, signed_ledger, monotonic_anchor, anchor_raw, ledger_raw, monotonic_raw, ledger_path

    def _validate_bootstrap_anchor(
        self, anchor: dict[str, Any], anchor_raw: bytes, resolved_ledger_path: Path,
    ) -> dict[str, Any]:
        """Bootstrap anchor contract, publisher seal and release/tree scope."""
        if not isinstance(anchor, dict) or set(anchor) != ANCHOR_FIELDS or anchor_raw != canonical(anchor):
            raise ActivationError("activation bootstrap anchor invalid")
        anchor_signature = anchor["anchor_hmac"]
        anchor_payload = {key: value for key, value in anchor.items() if key != "anchor_hmac"}
        if (
            not _is_hash(anchor_signature)
            or not hmac.compare_digest(seal(anchor_payload, self.publisher_key), anchor_signature)
            or anchor_payload.get("schema_version") != "1.0"
            or anchor_payload.get("ledger_path_hash") != _ledger_path_hash(resolved_ledger_path)
            or not isinstance(anchor_payload.get("ledger_id"), str)
            or not anchor_payload["ledger_id"]
            or not _is_hash(anchor_payload.get("release_envelope_hash"))
            or not _is_hash(anchor_payload.get("installed_tree_sha256"))
        ):
            raise ActivationError("activation bootstrap anchor signature or scope invalid")
        _datetime(anchor_payload.get("bootstrapped_at"), "activation anchor bootstrapped_at")
        return anchor_payload

    def _validate_ledger_seal(
        self, signed_ledger: dict[str, Any], ledger_raw: bytes,
    ) -> dict[str, Any]:
        """Ledger field closure and whole-ledger publisher signature."""
        if (
            not isinstance(signed_ledger, dict) or set(signed_ledger) != LEDGER_FIELDS
            or ledger_raw != canonical(signed_ledger)
        ):
            raise ActivationError("activation ledger invalid")
        ledger_hmac = signed_ledger["ledger_hmac"]
        ledger = {key: value for key, value in signed_ledger.items() if key != "ledger_hmac"}
        if not _is_hash(ledger_hmac) or not hmac.compare_digest(seal(ledger, self.publisher_key), ledger_hmac):
            raise ActivationError("activation ledger whole-ledger signature invalid")
        return ledger

    def _validate_monotonic_anchor(
        self, monotonic_anchor: dict[str, Any], monotonic_raw: bytes,
        ledger: dict[str, Any], ledger_raw: bytes,
    ) -> None:
        """Monotonic anchor shape, seal and binding to the current ledger facts."""
        if (
            not isinstance(monotonic_anchor, dict)
            or set(monotonic_anchor) != MONOTONIC_ANCHOR_FIELDS
            or monotonic_raw != canonical(monotonic_anchor)
        ):
            raise ActivationError("activation monotonic anchor invalid")
        monotonic_signature = monotonic_anchor["anchor_hmac"]
        monotonic_payload = {
            key: value for key, value in monotonic_anchor.items() if key != "anchor_hmac"
        }
        if (
            not _is_hash(monotonic_signature)
            or not hmac.compare_digest(seal(monotonic_payload, self.publisher_key), monotonic_signature)
            or monotonic_payload.get("schema_version") != "1.0"
            or monotonic_payload.get("ledger_id") != ledger.get("ledger_id")
            or monotonic_payload.get("ledger_path_hash") != ledger.get("ledger_path_hash")
            or monotonic_payload.get("release_envelope_hash") != ledger.get("release_envelope_hash")
            or monotonic_payload.get("installed_tree_sha256") != ledger.get("installed_tree_sha256")
            or monotonic_payload.get("ledger_sequence") != ledger.get("ledger_sequence")
            or monotonic_payload.get("ledger_file_hash") != sha256(ledger_raw)
            or monotonic_payload.get("state") != ledger.get("state")
        ):
            raise ActivationError("activation ledger rollback or monotonic anchor mismatch")
        _datetime(monotonic_payload.get("updated_at"), "activation monotonic anchor updated_at")

    def _validate_ledger_payload(
        self, anchor: dict[str, Any], ledger: dict[str, Any],
    ) -> None:
        """Ledger payload scope against the bootstrap anchor plus replay index."""
        if (
            set(ledger) != LEDGER_PAYLOAD_FIELDS
            or ledger.get("schema_version") != "1.0"
            or ledger.get("ledger_id") != anchor["ledger_id"]
            or ledger.get("ledger_path_hash") != anchor["ledger_path_hash"]
            or ledger.get("bootstrap_anchor_hash") != sha256(canonical(anchor))
            or isinstance(ledger.get("ledger_sequence"), bool)
            or not isinstance(ledger.get("ledger_sequence"), int)
            or ledger["ledger_sequence"] < 0
            or ledger.get("release_envelope_hash") != anchor["release_envelope_hash"]
            or ledger.get("installed_tree_sha256") != anchor["installed_tree_sha256"]
            or ledger.get("state") not in {"ACTIVATION_READY", "ACTIVATED_OBSERVING", "DEGRADED"}
            or not isinstance(ledger.get("consumed_authorization_refs"), list)
            or not isinstance(ledger.get("consumed_nonces"), list)
            or not isinstance(ledger.get("commands"), dict)
            or not isinstance(ledger.get("receipts"), list)
            or not isinstance(ledger.get("incident_receipts"), list)
        ):
            raise ActivationError("activation ledger scope or payload invalid")
        if (
            len(ledger["consumed_authorization_refs"]) != len(set(ledger["consumed_authorization_refs"]))
            or len(ledger["consumed_nonces"]) != len(set(ledger["consumed_nonces"]))
            or any(not isinstance(value, str) or not value for value in ledger["consumed_authorization_refs"])
            or any(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(value)) is None for value in ledger["consumed_nonces"])
        ):
            raise ActivationError("activation ledger replay index invalid")

    def _validate_activation_receipts(self, ledger: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Per-receipt seal, activation scope and identity uniqueness."""
        receipts: dict[str, dict[str, Any]] = {}
        for receipt in ledger["receipts"]:
            if not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS:
                raise ActivationError("activation ledger receipt invalid")
            unsigned = {key: value for key, value in receipt.items() if key != "controller_signature"}
            if not _is_hash(receipt.get("controller_signature")) or not hmac.compare_digest(
                seal(unsigned, self.publisher_key), receipt["controller_signature"]
            ):
                raise ActivationError("activation ledger receipt signature invalid")
            if (
                receipt.get("new_state") != "ACTIVATED_OBSERVING"
                or receipt.get("publisher") != self.publisher
                or receipt.get("release_envelope_hash") != ledger["release_envelope_hash"]
                or receipt.get("installed_tree_sha256") != ledger["installed_tree_sha256"]
                or not isinstance(receipt.get("gate_report_hashes"), list)
                or len(receipt["gate_report_hashes"]) != 44
                or len(receipt["gate_report_hashes"]) != len(set(receipt["gate_report_hashes"]))
                or any(not _is_hash(value) for value in receipt["gate_report_hashes"])
            ):
                raise ActivationError("activation ledger receipt state invalid")
            receipt_id = receipt.get("receipt_id")
            if not isinstance(receipt_id, str) or not receipt_id or receipt_id in receipts:
                raise ActivationError("activation ledger receipt identity invalid")
            receipts[receipt_id] = receipt
        return receipts

    def _validate_command_index(
        self, ledger: dict[str, Any], receipts: dict[str, dict[str, Any]],
    ) -> None:
        for idempotency_key, record in ledger["commands"].items():
            if (
                re.fullmatch(r"[A-Za-z0-9_-]{16,128}", str(idempotency_key)) is None
                or not isinstance(record, dict) or set(record) != COMMAND_RECORD_FIELDS
                or not _is_hash(record.get("command_hash"))
                or record.get("receipt_id") not in receipts
                or receipts[record["receipt_id"]].get("command_id") != record.get("command_id")
                or receipts[record["receipt_id"]].get("command_hash") != record.get("command_hash")
                or receipts[record["receipt_id"]].get("idempotency_key") != idempotency_key
            ):
                raise ActivationError("activation ledger command index invalid")

    def _validate_incident_receipts(self, ledger: dict[str, Any]) -> None:
        incident_ids: set[str] = set()
        for receipt in ledger["incident_receipts"]:
            if not isinstance(receipt, dict) or set(receipt) != INCIDENT_RECEIPT_FIELDS:
                raise ActivationError("incident ledger receipt invalid")
            unsigned = {key: value for key, value in receipt.items() if key != "controller_signature"}
            if not _is_hash(receipt.get("controller_signature")) or not hmac.compare_digest(
                seal(unsigned, self.publisher_key), receipt["controller_signature"],
            ):
                raise ActivationError("incident ledger receipt signature invalid")
            if (
                receipt.get("previous_state") != "ACTIVATED_OBSERVING"
                or receipt.get("new_state") != "DEGRADED"
                or receipt.get("release_envelope_hash") != ledger["release_envelope_hash"]
                or receipt.get("installed_tree_sha256") != ledger["installed_tree_sha256"]
                or receipt.get("requested_action") != "STOP_NEW_TASKS"
                or receipt.get("issuer") != "IncidentAuthority/v1"
                or not _is_hash(receipt.get("signal_hash"))
                or not _is_hash(receipt.get("issuer_key_id"))
                or not isinstance(receipt.get("capability"), str)
                or not receipt["capability"]
                or receipt.get("severity") not in {"P0", "P1", "P2"}
                or not isinstance(receipt.get("evidence_hashes"), list)
                or not receipt["evidence_hashes"]
                or len(receipt["evidence_hashes"]) != len(set(receipt["evidence_hashes"]))
                or any(not _is_hash(value) for value in receipt["evidence_hashes"])
            ):
                raise ActivationError("incident ledger receipt scope invalid")
            _datetime(receipt.get("observed_at"), "incident receipt observed_at")
            _datetime(receipt.get("degraded_at"), "incident receipt degraded_at")
            receipt_id = receipt.get("receipt_id")
            if not isinstance(receipt_id, str) or not receipt_id or receipt_id in incident_ids:
                raise ActivationError("incident ledger receipt identity invalid")
            incident_ids.add(receipt_id)

    def _read_ledger(self, ledger_path: Path) -> dict[str, Any]:
        anchor, signed_ledger, monotonic_anchor, anchor_raw, ledger_raw, monotonic_raw, resolved = (
            self._load_signed_ledger_files(ledger_path)
        )
        anchor_payload = self._validate_bootstrap_anchor(anchor, anchor_raw, resolved)
        ledger = self._validate_ledger_seal(signed_ledger, ledger_raw)
        self._validate_monotonic_anchor(monotonic_anchor, monotonic_raw, ledger, ledger_raw)
        self._validate_ledger_payload(anchor, ledger)
        receipts = self._validate_activation_receipts(ledger)
        self._validate_command_index(ledger, receipts)
        self._validate_incident_receipts(ledger)
        counts = (
            len(ledger["commands"]), len(receipts), len(ledger["consumed_authorization_refs"]),
            len(ledger["consumed_nonces"]), len(ledger["incident_receipts"]),
        )
        if (ledger["state"] == "ACTIVATION_READY" and counts != (0, 0, 0, 0, 0)) or (
            ledger["state"] == "ACTIVATED_OBSERVING" and counts != (1, 1, 1, 1, 0)
        ) or (
            ledger["state"] == "DEGRADED" and counts != (1, 1, 1, 1, 1)
        ):
            raise ActivationError("activation ledger state cardinality invalid")
        return ledger

    def _write_ledger(self, ledger_path: Path, ledger: dict[str, Any]) -> None:
        ledger_path, _anchor, _lock = _ledger_paths(ledger_path)
        monotonic_anchor_path = _monotonic_anchor_path(ledger_path)
        if set(ledger) != LEDGER_PAYLOAD_FIELDS:
            raise ActivationError("activation ledger payload fields invalid")
        if not monotonic_anchor_path.is_file():
            raise ActivationError("activation monotonic anchor missing; refuse state mutation")
        sequence = ledger.get("ledger_sequence")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
            raise ActivationError("activation ledger sequence invalid")
        ledger["ledger_sequence"] = sequence + 1
        signed = {**ledger, "ledger_hmac": seal(ledger, self.publisher_key)}
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=ledger_path.name + ".", suffix=".tmp", dir=ledger_path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(canonical(signed))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, ledger_path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        monotonic_payload = {
            "schema_version": "1.0", "ledger_id": ledger["ledger_id"],
            "ledger_path_hash": ledger["ledger_path_hash"],
            "release_envelope_hash": ledger["release_envelope_hash"],
            "installed_tree_sha256": ledger["installed_tree_sha256"],
            "ledger_sequence": ledger["ledger_sequence"],
            "ledger_file_hash": sha256(canonical(signed)), "state": ledger["state"],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        signed_anchor = {
            **monotonic_payload, "anchor_hmac": seal(monotonic_payload, self.publisher_key),
        }
        fd, temporary = tempfile.mkstemp(
            prefix=monotonic_anchor_path.name + ".", suffix=".tmp",
            dir=monotonic_anchor_path.parent,
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(canonical(signed_anchor))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, monotonic_anchor_path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def initialize_ledger(
        self, ledger_path: Path, release_envelope_hash: str, installed_tree_sha256: str,
    ) -> dict[str, Any]:
        return initialize_activation_ledger(
            ledger_path, self.publisher_key, release_envelope_hash, installed_tree_sha256,
        )

    def activate(
        self,
        reports_root: Path,
        command: dict[str, Any],
        authorization_consumption: dict[str, Any],
        authorization_consumption_signature: str,
        ledger_path: Path,
        activation_callback: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> dict[str, Any]:
        command_hash, window_starts, window_expires = self._validate_command(command)
        self._validate_consumption(
            authorization_consumption, authorization_consumption_signature, command,
            window_starts=window_starts, window_expires=window_expires,
        )
        with _exclusive_ledger_lock(ledger_path):
            return self._activate_locked(
                reports_root, command, authorization_consumption, ledger_path,
                activation_callback, command_hash,
            )

    def _activate_locked(
        self,
        reports_root: Path,
        command: dict[str, Any],
        authorization_consumption: dict[str, Any],
        ledger_path: Path,
        activation_callback: Callable[[dict[str, Any]], dict[str, Any]] | None,
        command_hash: str,
    ) -> dict[str, Any]:
        ledger = self._read_ledger(ledger_path)
        if (
            ledger["release_envelope_hash"] != command["release_envelope_hash"]
            or ledger["installed_tree_sha256"] != command["expected_installed_tree_sha256"]
        ):
            raise ActivationError("activation command does not match bootstrapped ledger scope")
        idempotency_key = command["idempotency_key"]
        previous = ledger["commands"].get(idempotency_key)
        if previous is not None:
            if previous.get("command_hash") != command_hash or previous.get("command_id") != command["command_id"]:
                raise ActivationError("activation idempotency drift")
            for receipt in ledger["receipts"]:
                if receipt.get("receipt_id") == previous.get("receipt_id"):
                    return receipt
            raise ActivationError("activation idempotency receipt missing")
        if any(record.get("command_id") == command["command_id"] for record in ledger["commands"].values()):
            raise ActivationError("activation command replay")
        consumption_ref = authorization_consumption["receipt_id"]
        if consumption_ref in ledger["consumed_authorization_refs"] or authorization_consumption["nonce"] in ledger["consumed_nonces"]:
            raise ActivationError("activation authorization consumption replay")
        if ledger.get("state") != "ACTIVATION_READY":
            raise ActivationError("activation ledger is not ACTIVATION_READY")
        assessment = self.assess(
            reports_root, command["release_envelope_hash"],
            not_after=_datetime(command["issued_at"], "activation command issued_at"),
        )
        if assessment["status"] != "ACTIVATION_READY":
            raise ActivationError("all PRE/LIVE gates must pass before activation")
        if activation_callback is None:
            raise ActivationError("formal host activation callback required")
        host_receipt = activation_callback(dict(command))
        if (
            not isinstance(host_receipt, dict)
            or set(host_receipt) != HOST_RECEIPT_FIELDS
            or host_receipt.get("schema_version") != "1.0"
            or host_receipt.get("status") != "ACTIVATED"
            or host_receipt.get("command_id") != command["command_id"]
            or host_receipt.get("idempotency_key") != idempotency_key
            or not _is_hash(host_receipt.get("installed_tree_sha256"))
        ):
            raise ActivationError("formal host activation receipt invalid")
        _datetime(host_receipt.get("observed_at"), "host receipt observed_at")
        installed_tree = host_receipt["installed_tree_sha256"]
        if installed_tree != command["expected_installed_tree_sha256"]:
            raise ActivationError("installed tree does not match activation command")
        receipt = {
            "schema_version": "1.0", "receipt_id": f"activation-{command_hash[:24]}",
            "command_id": command["command_id"], "command_hash": command_hash,
            "idempotency_key": idempotency_key, "cutover_id": command["cutover_id"],
            "window_id": command["window_id"], "window_starts_at": command["window_starts_at"],
            "window_expires_at": command["window_expires_at"], "previous_state": "ACTIVATION_READY",
            "new_state": "ACTIVATED_OBSERVING",
            "release_envelope_hash": command["release_envelope_hash"],
            "profile_hash": command["profile_hash"],
            "manual_bundle_generation": command["manual_bundle_generation"],
            "manual_bundle_hash": command["manual_bundle_hash"],
            "authorization_consumption_ref": consumption_ref,
            "authorization_consumption_hash": command["authorization_consumption_hash"],
            "installed_tree_sha256": installed_tree, "publisher": command["publisher"],
            "gate_report_hashes": assessment["validated_report_hashes"],
            "host_receipt_hash": sha256(canonical(host_receipt)),
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        receipt["controller_signature"] = seal(receipt, self.publisher_key)
        ledger["state"] = "ACTIVATED_OBSERVING"
        ledger["consumed_authorization_refs"].append(consumption_ref)
        ledger["consumed_nonces"].append(authorization_consumption["nonce"])
        ledger["commands"][idempotency_key] = {
            "command_id": command["command_id"], "command_hash": command_hash,
            "receipt_id": receipt["receipt_id"],
        }
        ledger["receipts"].append(receipt)
        self._write_ledger(ledger_path, ledger)
        return receipt


class IncidentController:
    """Consume one external incident signal and only degrade an activated ledger."""

    def __init__(self, incident_authority_key: bytes, publisher_key: bytes) -> None:
        if min(len(incident_authority_key), len(publisher_key)) < 32:
            raise ActivationError("incident verification key too short")
        if hmac.compare_digest(sha256(incident_authority_key), sha256(publisher_key)):
            raise ActivationError("incident authority key must be independent from publisher key")
        self.incident_authority_key = incident_authority_key
        self.publisher_key = publisher_key
        self.ledger_controller = ActivationController(None, publisher_key, publisher_key)

    def _validate_signal(self, signal: dict[str, Any]) -> tuple[str, datetime]:
        if not isinstance(signal, dict) or set(signal) != INCIDENT_SIGNAL_FIELDS:
            raise ActivationError("incident signal contract invalid")
        if signal.get("schema_version") != "1.0" or signal.get("issuer") != "IncidentAuthority/v1":
            raise ActivationError("incident signal issuer invalid")
        if signal.get("requested_action") != "STOP_NEW_TASKS" or signal.get("severity") not in {"P0", "P1", "P2"}:
            raise ActivationError("incident signal action or severity invalid")
        for field in ("signal_id", "capability"):
            if not isinstance(signal.get(field), str) or not signal[field]:
                raise ActivationError(f"incident signal {field} invalid")
        for field in ("release_envelope_hash", "installed_tree_sha256", "issuer_key_id", "issuer_signature"):
            if not _is_hash(signal.get(field)):
                raise ActivationError(f"incident signal {field} invalid")
        evidence_hashes = signal.get("evidence_hashes")
        if (
            not isinstance(evidence_hashes, list)
            or not evidence_hashes
            or len(evidence_hashes) != len(set(evidence_hashes))
            or any(not _is_hash(value) for value in evidence_hashes)
        ):
            raise ActivationError("incident signal evidence hashes invalid")
        if signal["issuer_key_id"] != sha256(self.incident_authority_key):
            raise ActivationError("incident signal key identity invalid")
        unsigned = {key: value for key, value in signal.items() if key != "issuer_signature"}
        if not hmac.compare_digest(seal(unsigned, self.incident_authority_key), signal["issuer_signature"]):
            raise ActivationError("incident signal signature invalid")
        now = datetime.now(timezone.utc)
        observed = _datetime(signal.get("observed_at"), "incident observed_at")
        expires = _datetime(signal.get("expires_at"), "incident expires_at")
        if observed > now or not observed <= now < expires or expires - observed > INCIDENT_SIGNAL_MAX_TTL:
            raise ActivationError("incident signal outside validity window")
        return sha256(canonical(signal)), observed

    def degrade(self, ledger_path: Path, signal: dict[str, Any]) -> dict[str, Any]:
        signal_hash, observed = self._validate_signal(signal)
        with _exclusive_ledger_lock(ledger_path):
            ledger = self.ledger_controller._read_ledger(ledger_path)
            if ledger["state"] != "ACTIVATED_OBSERVING":
                raise ActivationError("incident transition requires ACTIVATED_OBSERVING")
            if (
                signal["release_envelope_hash"] != ledger["release_envelope_hash"]
                or signal["installed_tree_sha256"] != ledger["installed_tree_sha256"]
            ):
                raise ActivationError("incident signal release or installed tree binding mismatch")
            activated_at = _datetime(ledger["receipts"][0]["observed_at"], "activation observed_at")
            if observed < activated_at:
                raise ActivationError("incident signal predates activation")
            degraded_at = datetime.now(timezone.utc).isoformat()
            receipt = {
                "schema_version": "1.0", "receipt_id": f"incident-{signal_hash[:24]}",
                "signal_id": signal["signal_id"], "signal_hash": signal_hash,
                "previous_state": "ACTIVATED_OBSERVING", "new_state": "DEGRADED",
                "release_envelope_hash": signal["release_envelope_hash"],
                "installed_tree_sha256": signal["installed_tree_sha256"],
                "capability": signal["capability"], "severity": signal["severity"],
                "evidence_hashes": signal["evidence_hashes"],
                "requested_action": signal["requested_action"], "issuer": signal["issuer"],
                "issuer_key_id": signal["issuer_key_id"], "observed_at": signal["observed_at"],
                "degraded_at": degraded_at,
            }
            receipt["controller_signature"] = seal(receipt, self.publisher_key)
            ledger["state"] = "DEGRADED"
            ledger["incident_receipts"].append(receipt)
            self.ledger_controller._write_ledger(ledger_path, ledger)
            return receipt


def read_verified_activation_ledger(
    ledger_path: Path,
    publisher_key: bytes,
    *,
    registry_path: Path | None = None,
) -> dict[str, Any]:
    """Read the authenticated ledger so DEGRADED cannot be hidden by host-probe failure."""

    controller = ActivationController(
        None, publisher_key, publisher_key, registry_path=registry_path,
    )
    ledger = controller._read_ledger(ledger_path)
    if ledger["state"] == "DEGRADED":
        incident = ledger["incident_receipts"][0]
        raise IncidentDegradedError(
            f"activation degraded by incident:{incident['signal_id']}:{incident['capability']}; human takeover required"
        )
    return ledger


def verify_activation_state(
    ledger_path: Path,
    publisher_key: bytes,
    *,
    expected_release_envelope_hash: str,
    expected_installed_tree_sha256: str,
    registry_path: Path | None = None,
) -> dict[str, Any]:
    """Read-only runtime verifier for the authenticated, path-scoped activation ledger."""

    if not _is_hash(expected_release_envelope_hash) or not _is_hash(expected_installed_tree_sha256):
        raise ActivationError("runtime activation scope invalid")
    ledger = read_verified_activation_ledger(
        ledger_path, publisher_key, registry_path=registry_path,
    )
    if ledger["release_envelope_hash"] != expected_release_envelope_hash:
        raise ActivationError("activation release envelope does not match qualified host")
    if ledger["installed_tree_sha256"] != expected_installed_tree_sha256:
        raise ActivationError("activation installed tree does not match qualified host")
    if ledger["state"] != "ACTIVATED_OBSERVING" or len(ledger["receipts"]) != 1:
        raise ActivationError("activation state is not activated")
    receipt = ledger["receipts"][0]
    return {
        "schema_version": "1.0", "status": "PASS", "state": ledger["state"],
        "ledger_id": ledger["ledger_id"],
        "release_envelope_hash": ledger["release_envelope_hash"],
        "installed_tree_sha256": ledger["installed_tree_sha256"],
        "activation_receipt_id": receipt["receipt_id"],
        "gate_report_count": len(receipt["gate_report_hashes"]),
    }
