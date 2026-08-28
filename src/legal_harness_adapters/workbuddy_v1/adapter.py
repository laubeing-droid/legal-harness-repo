"""WorkBuddy Adapter v1: raw WorkBuddy surface mapped onto LHRP-1 (unified v3 U4).

Owns every WorkBuddy-private concern: host probe receipts, executable/plugin
tree hashing, broker HMAC verification, raw event vocabulary and the
raw→canonical mapping. The adapter never imports MatterStore, QC, Providers,
manuals or Finalization; Core duties live in src/legal_harness.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from legal_harness.runtime.protocol import (
    AdapterAttestation,
    CanonicalDispatchRequest,
    CanonicalRuntimeEvent,
    RuntimeMetadata,
    RuntimeOutboundEnvelope,
    RuntimePort,
    RuntimeProbeReceipt,
)
from legal_harness.runtime.evidence import EvidenceRejected

PROTOCOL_VERSION_LHRP = "LHRP-1"
MAPPING_VERSION = "workbuddy-v1"

EVENT_FIELDS = frozenset({
    "schema_version", "event_id", "dispatch_id", "sequence", "event_type", "outcome",
    "role_id", "agent_type", "child_session_id", "ticket_hash", "result_hash",
    "transcript_hash", "observed_at", "broker_signature",
})
BUNDLE_FIELDS = frozenset({"schema_version", "dispatch_id", "capability_lease", "events"})
SUCCESS_SEQUENCE = (
    ("PreToolUse", "PASS"),
    ("SubagentStart", "PASS"),
    ("SubagentStop", "PASS"),
    ("PostToolUse", "PASS"),
)
RAW_TO_CANONICAL_KIND = {
    "PreToolUse": "DISPATCH_ACCEPTED",
    "SubagentStart": "NODE_STARTED",
    "SubagentStop": "NODE_FINISHED",
    "PostToolUse": "DISPATCH_CONFIRMED",
    "SessionStart": "NODE_STARTED",
    "SessionEnd": "NODE_FAILED",
}
HOST_PROBE_MAX_TTL = timedelta(minutes=5)
HOST_PROBE_RECEIPT_PATH = Path("host/host-probe-receipt.json")
HOST_PROBE_RECEIPT_FIELDS = frozenset({
    "schema_version", "receipt_id", "status", "build", "executable_hash",
    "plugin_root_hash", "release_envelope_hash", "installed_tree_sha256",
    "qualified_for_production", "registry_qualified", "hooks_complete",
    "hooks_fail_closed", "restricted_leaf", "exact_agent_runtime",
    "reasons", "observed_at", "expires_at", "host_signature",
})
HOST_PROBE_BOOLEAN_FIELDS = (
    "qualified_for_production", "registry_qualified", "hooks_complete",
    "hooks_fail_closed", "restricted_leaf", "exact_agent_runtime",
)


class HostAdapterUnavailable(RuntimeError):
    pass


# Backwards-compatible name: one shared evidence taxonomy across raw and
# canonical paths (same class object, not a subclass).
HostEvidenceRejected = EvidenceRejected


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


@dataclass(frozen=True)
class HostProbe:
    status: str
    build: str | None
    executable_hash: str | None
    reasons: tuple[str, ...]
    evidence_ref: str
    plugin_root_hash: str | None = None
    release_envelope_hash: str | None = None
    installed_tree_sha256: str | None = None

    @property
    def ready(self) -> bool:
        return self.status == "READY"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status, "build": self.build, "executable_hash": self.executable_hash,
            "plugin_root_hash": self.plugin_root_hash,
            "release_envelope_hash": self.release_envelope_hash,
            "installed_tree_sha256": self.installed_tree_sha256,
            "reasons": list(self.reasons), "evidence_ref": self.evidence_ref,
        }


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _aware_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone_aware_datetime_required")
    return value.astimezone(UTC)


def _parse_rfc3339(value: object, *, require_utc: bool = False) -> datetime:
    text = str(value)
    pattern = (
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)"
        if require_utc
        else r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
    )
    if re.fullmatch(pattern, text) is None:
        raise ValueError("rfc3339_datetime_required")
    return _aware_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def hash_plugin_tree(root: Path) -> str:
    if not root.is_dir():
        raise OSError("plugin_root_missing")
    rows: list[dict[str, str]] = []
    for path in sorted(root.rglob("*"), key=lambda value: value.relative_to(root).as_posix().encode("utf-8")):
        if path.is_symlink():
            raise ValueError("plugin_root_link_forbidden")
        if path.is_file():
            rows.append({"path": path.relative_to(root).as_posix(), "sha256": _sha256_file(path)})
    return hashlib.sha256(_canonical(rows)).hexdigest()


def hash_installer_v1_tree(root: Path) -> str:
    """Recompute installer_service._safe_extract's installed_tree_sha256 byte-for-byte."""

    if not root.is_dir():
        raise OSError("plugin_root_missing")
    rows: list[dict[str, str]] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("plugin_root_link_forbidden")
        if path.is_file():
            rows.append({"path": path.relative_to(root).as_posix(), "sha256": _sha256_file(path)})
    raw = (
        json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class WorkBuddyHostAdapter:
    """Production adapter opens only from an external host-sealed probe receipt."""

    def __init__(
        self,
        state_root: Path | None = None,
        *,
        verification_key: bytes | None = None,
        executable_path: Path | None = None,
        plugin_root: Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if state_root is None:
            configured = os.environ.get("LH_LEGAL_STATE_ROOT")
            if configured:
                candidate = Path(configured)
                if not candidate.is_absolute() or _has_link_component(candidate):
                    raise HostAdapterUnavailable("lh_legal_state_root_not_absolute_regular_path")
                state_root = candidate
            else:
                state_root = Path.home() / ".workbuddy/state/legal-harness"
        self.state_root = state_root.resolve()
        self.probe_path = self.state_root / HOST_PROBE_RECEIPT_PATH
        self.verification_key = verification_key
        self.executable_path = (executable_path or _default_workbuddy_executable()).resolve()
        configured_plugin = os.environ.get("WORKBUDDY_PLUGIN_ROOT")
        if configured_plugin:
            configured_path = Path(configured_plugin)
            if not configured_path.is_absolute() or _has_link_component(configured_path):
                raise HostAdapterUnavailable("workbuddy_plugin_root_not_absolute_regular_directory")
        self.plugin_root = (
            plugin_root or (Path(configured_plugin) if configured_plugin else _default_plugin_root())
        ).resolve()
        if not self.plugin_root.is_dir() or self.plugin_root.is_symlink():
            raise HostAdapterUnavailable("workbuddy_plugin_root_not_absolute_regular_directory")
        self.clock = clock or (lambda: datetime.now(UTC))

    def probe(self) -> HostProbe:
        try:
            raw = self.probe_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._closed("host_probe_receipt_missing")
        except OSError:
            return self._closed("host_probe_receipt_unreadable")
        try:
            receipt = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return self._closed("host_probe_receipt_corrupt")
        if (
            not isinstance(receipt, dict) or set(receipt) != HOST_PROBE_RECEIPT_FIELDS
            or receipt.get("schema_version") != "1.0"
        ):
            return self._closed("host_probe_receipt_fields_not_closed")
        try:
            key = self.verification_key or load_protected_key("LH_HOST_BROKER_VERIFY_KEY")
        except (HostAdapterUnavailable, OSError, TypeError):
            return self._closed("host_probe_verification_key_missing_or_invalid")
        if len(key) < 32:
            return self._closed("host_probe_verification_key_missing_or_invalid")
        unsigned = {name: value for name, value in receipt.items() if name != "host_signature"}
        expected_signature = hmac.new(key, _canonical(unsigned), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(str(receipt["host_signature"]), expected_signature):
            return self._closed("host_probe_receipt_signature_invalid")
        reasons = receipt["reasons"]
        fields_valid = bool(
            receipt["status"] in {"READY", "CLOSED_BLOCK"}
            and isinstance(receipt["receipt_id"], str) and receipt["receipt_id"].strip()
            and isinstance(receipt["build"], str) and receipt["build"].strip()
            and isinstance(receipt["executable_hash"], str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", receipt["executable_hash"])
            and isinstance(receipt["plugin_root_hash"], str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", receipt["plugin_root_hash"])
            and isinstance(receipt["release_envelope_hash"], str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", receipt["release_envelope_hash"])
            and isinstance(receipt["installed_tree_sha256"], str)
            and re.fullmatch(r"[0-9a-fA-F]{64}", receipt["installed_tree_sha256"])
            and isinstance(receipt["observed_at"], str) and receipt["observed_at"].strip()
            and isinstance(receipt["expires_at"], str) and receipt["expires_at"].strip()
            and isinstance(reasons, list) and all(isinstance(value, str) and value for value in reasons)
            and all(type(receipt[field]) is bool for field in HOST_PROBE_BOOLEAN_FIELDS)
        )
        if not fields_valid:
            return self._closed("host_probe_receipt_values_invalid")
        try:
            observed_at = _parse_rfc3339(receipt["observed_at"], require_utc=True)
            expires_at = _parse_rfc3339(receipt["expires_at"], require_utc=True)
            now = _aware_utc(self.clock())
        except (TypeError, ValueError):
            return self._closed("host_probe_receipt_time_invalid")
        if observed_at > now:
            return self._closed("host_probe_receipt_from_future")
        if expires_at <= observed_at or expires_at - observed_at > HOST_PROBE_MAX_TTL:
            return self._closed("host_probe_receipt_ttl_invalid")
        if now >= expires_at:
            return self._closed("host_probe_receipt_expired")
        ready = bool(
            receipt["status"] == "READY"
            and all(receipt[field] is True for field in HOST_PROBE_BOOLEAN_FIELDS)
            and not reasons
        )
        if receipt["status"] == "CLOSED_BLOCK" and reasons:
            return HostProbe(
                "CLOSED_BLOCK", receipt["build"], receipt["executable_hash"].lower(),
                tuple(reasons), self._evidence_ref(),
                receipt["plugin_root_hash"].lower(), receipt["release_envelope_hash"].lower(),
                receipt["installed_tree_sha256"].lower(),
            )
        if not ready:
            return self._closed("qualified_host_evidence_incomplete")
        try:
            current_executable_hash = _sha256_file(self.executable_path)
        except OSError:
            return self._closed("host_executable_missing_or_unreadable")
        if not hmac.compare_digest(current_executable_hash, receipt["executable_hash"].lower()):
            return self._closed("host_executable_hash_drift")
        try:
            current_plugin_root_hash = hash_plugin_tree(self.plugin_root)
        except (OSError, ValueError):
            return self._closed("host_plugin_root_missing_or_unreadable")
        if not hmac.compare_digest(current_plugin_root_hash, receipt["plugin_root_hash"].lower()):
            return self._closed("host_plugin_root_hash_drift")
        try:
            current_installed_tree = hash_installer_v1_tree(self.plugin_root)
        except (OSError, ValueError):
            return self._closed("host_installed_tree_missing_or_unreadable")
        if not hmac.compare_digest(current_installed_tree, receipt["installed_tree_sha256"].lower()):
            return self._closed("host_installed_tree_hash_drift")
        return HostProbe(
            "READY", receipt["build"], receipt["executable_hash"].lower(), (), self._evidence_ref(),
            current_plugin_root_hash, receipt["release_envelope_hash"].lower(), current_installed_tree,
        )

    def _closed(self, reason: str) -> HostProbe:
        return HostProbe("CLOSED_BLOCK", None, None, (reason,), self._evidence_ref())

    @staticmethod
    def _evidence_ref() -> str:
        return "state://" + HOST_PROBE_RECEIPT_PATH.as_posix()

    def require_ready(self) -> HostProbe:
        probe = self.probe()
        if not probe.ready:
            raise HostAdapterUnavailable("no_qualified_workbuddy_host")
        return probe


def _default_plugin_root() -> Path:
    from pathlib import Path as _P

    return _P(__file__).resolve().parents[4]


def _default_workbuddy_executable() -> Path:
    if os.environ.get("ProgramFiles"):
        program_files = Path(os.environ["ProgramFiles"])
    else:
        program_files = Path(os.environ.get("SystemDrive", "C:")) / "Program Files"
    return program_files / "WorkBuddy" / "WorkBuddy.exe"


def load_protected_key(environment_name: str) -> bytes:
    path_value = os.environ.get(environment_name)
    if not path_value:
        raise HostAdapterUnavailable(f"{environment_name.lower()}_missing")
    candidate = Path(path_value)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise HostAdapterUnavailable(f"{environment_name.lower()}_not_absolute_protected_file")
    configured_root = os.environ.get("LH_LEGAL_STATE_ROOT")
    if configured_root:
        state_candidate = Path(configured_root)
        if not state_candidate.is_absolute() or _has_link_component(state_candidate):
            raise HostAdapterUnavailable("lh_legal_state_root_not_absolute_regular_path")
        state_root = state_candidate.resolve()
    else:
        state_root = (Path.home() / ".workbuddy/state/legal-harness").resolve()
    path = candidate.resolve()
    if path.parent != (state_root / "credentials").resolve() or not path.is_file() or path.is_symlink():
        raise HostAdapterUnavailable(f"{environment_name.lower()}_outside_protected_credentials")
    try:
        content = path.read_bytes()
    except OSError as error:
        raise HostAdapterUnavailable(f"{environment_name.lower()}_unreadable") from error
    if len(content) < 32:
        raise HostAdapterUnavailable(f"{environment_name.lower()}_invalid")
    return content


def verify_raw_events(
    dispatch_view: dict[str, Any], raw_events: Any, *, broker_verification_key: bytes,
    clock: Callable[[], datetime],
) -> list[tuple[str, dict[str, Any]]]:
    """Verify broker-authenticated raw WorkBuddy events against a dispatch view."""
    if not isinstance(raw_events, list) or not raw_events:
        raise HostEvidenceRejected("host_events_missing")
    try:
        dispatch_started_at = _parse_rfc3339(dispatch_view["created_at"])
        dispatch_expires_at = _parse_rfc3339(dispatch_view["expires_at"])
        accepted_at = _aware_utc(clock())
    except (KeyError, TypeError, ValueError) as error:
        raise HostEvidenceRejected("host_dispatch_time_invalid") from error
    verified: list[tuple[str, dict[str, Any]]] = []
    previous_observed_at: datetime | None = None
    for index, event in enumerate(raw_events):
        if not isinstance(event, dict) or set(event) != EVENT_FIELDS or event.get("schema_version") != "1.0":
            raise HostEvidenceRejected("host_event_fields_not_closed")
        unsigned = {key: value for key, value in event.items() if key != "broker_signature"}
        expected_signature = hmac.new(broker_verification_key, _canonical(unsigned), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(str(event["broker_signature"]), expected_signature):
            raise HostEvidenceRejected("host_event_signature_invalid")
        if event["sequence"] != index or event["dispatch_id"] != dispatch_view["dispatch_id"]:
            raise HostEvidenceRejected("host_event_sequence_invalid")
        if event["ticket_hash"] != dispatch_view["ticket_hash"]:
            raise HostEvidenceRejected("host_event_ticket_mismatch")
        if event["role_id"] != dispatch_view["role_id"] or event["agent_type"] != dispatch_view["role_id"]:
            raise HostEvidenceRejected("host_event_agent_binding_invalid")
        session = event["child_session_id"]
        if session is not None and (not isinstance(session, str) or not session.strip()):
            raise HostEvidenceRejected("host_event_child_session_invalid")
        try:
            observed_at = _parse_rfc3339(event["observed_at"])
        except (TypeError, ValueError) as error:
            raise HostEvidenceRejected("host_event_time_invalid") from error
        if not dispatch_started_at <= observed_at <= dispatch_expires_at or observed_at > accepted_at:
            raise HostEvidenceRejected("host_event_outside_dispatch_window")
        if previous_observed_at is not None and observed_at <= previous_observed_at:
            raise HostEvidenceRejected("host_event_time_not_monotonic")
        previous_observed_at = observed_at
        event_hash = hashlib.sha256(_canonical(event)).hexdigest()
        verified.append((event_hash, event))
    return verified


def child_session_of(events: list[tuple[str, dict[str, Any]]]) -> str | None:
    sessions = {event["child_session_id"] for _, event in events if event["child_session_id"] is not None}
    if len(sessions) > 1:
        raise HostEvidenceRejected("child_session_changed")
    return next(iter(sessions), None)


def success_child_session_of(events: list[tuple[str, dict[str, Any]]]) -> str:
    required = {
        event["event_type"]: event["child_session_id"]
        for _, event in events
        if event["event_type"] in {"SubagentStart", "SubagentStop", "PostToolUse"}
    }
    sessions = [required.get(event_type) for event_type in ("SubagentStart", "SubagentStop", "PostToolUse")]
    if any(not isinstance(session, str) or not session.strip() for session in sessions):
        raise HostEvidenceRejected("success_child_session_missing")
    if len(set(sessions)) != 1:
        raise HostEvidenceRejected("success_child_session_changed")
    return str(sessions[0])


def terminal_state_of(sequence: tuple[tuple[str, str], ...]) -> str:
    if sequence == (("PreToolUse", "REJECT"),):
        return "REJECTED"
    if sequence == (("PreToolUse", "TIMEOUT"),):
        return "TIMED_OUT"
    if sequence == (("PreToolUse", "ERROR"),):
        return "REJECTED"
    if sequence == (("PreToolUse", "PASS"), ("SubagentStart", "FAIL")):
        return "REJECTED"
    if sequence == (("PreToolUse", "PASS"), ("SubagentStart", "PASS"), ("SessionEnd", "ERROR")):
        return "REJECTED"
    if len(sequence) in {3, 4} and sequence[:2] == SUCCESS_SEQUENCE[:2] and sequence[2][0] == "SubagentStop":
        if len(sequence) == 4 and sequence[3] != ("PostToolUse", "PASS"):
            raise HostEvidenceRejected("host_event_terminal_sequence_invalid")
        if sequence[2][1] == "CANCEL":
            return "CANCELLED"
        if sequence[2][1] == "TIMEOUT":
            return "TIMED_OUT"
        if sequence[2][1] in {"FAIL", "ERROR"}:
            return "REJECTED"
    raise HostEvidenceRejected("host_event_terminal_sequence_invalid")


def canonical_event_of(event: dict[str, Any]) -> CanonicalRuntimeEvent:
    return CanonicalRuntimeEvent(
        event_id=str(event["event_id"]), dispatch_id=str(event["dispatch_id"]),
        sequence=int(event["sequence"]), event_kind=RAW_TO_CANONICAL_KIND[str(event["event_type"])],
        outcome=str(event["outcome"]), role_id=str(event["role_id"]),
        child_session_id=event["child_session_id"], ticket_hash=str(event["ticket_hash"]),
        result_hash=event["result_hash"], transcript_hash=event["transcript_hash"],
        observed_at=str(event["observed_at"]),
    )


class WorkBuddyAdapter(RuntimePort):
    """LHRP-1 port over the WorkBuddy raw surface."""

    adapter_id = "workbuddy-v1"

    def __init__(
        self, host: WorkBuddyHostAdapter | None, *, broker_verification_key: bytes,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.host = host
        self.broker_verification_key = broker_verification_key
        self.clock = clock or (lambda: datetime.now(UTC))

    def metadata(self) -> RuntimeMetadata:
        return RuntimeMetadata(
            adapter_id=self.adapter_id, adapter_version="1.0.0", runtime_kind="workbuddy",
            transport="workbuddy-host-broker",
            capabilities=("dispatch", "events", "attestation"),
        )

    def probe(self) -> RuntimeProbeReceipt:
        if self.host is None:
            raise HostAdapterUnavailable("workbuddy_host_not_composed")
        host_probe = self.host.probe()
        now = self.clock()
        return RuntimeProbeReceipt(
            receipt_id="wb-probe-" + hashlib.sha256(_canonical(host_probe.as_dict())).hexdigest()[:16],
            runtime_kind="workbuddy", status=host_probe.status,
            reasons=tuple(host_probe.reasons), observed_at=now.isoformat(),
            expires_at=(now + HOST_PROBE_MAX_TTL).isoformat(),
            host_identity=host_probe.executable_hash,
            release_envelope_hash=host_probe.release_envelope_hash,
            installed_tree_sha256=host_probe.installed_tree_sha256,
        )

    def encode_dispatch(self, request: CanonicalDispatchRequest) -> RuntimeOutboundEnvelope:
        payload = {
            "dispatch_request": request.as_dict(),
            "leaf_simulation": {"network_access": False, "spawn_agents": False},
        }
        return RuntimeOutboundEnvelope(
            envelope_id="wb-envelope-" + secrets.token_hex(8),
            dispatch_id=request.dispatch_id, runtime_kind="workbuddy", payload=payload,
        )

    def verify_and_normalize(
        self, raw_bundle: Any, dispatch_view: dict[str, Any] | None = None,
    ) -> tuple[list[CanonicalRuntimeEvent], list[tuple[str, dict[str, Any]]], AdapterAttestation]:
        if dispatch_view is None:
            raise HostEvidenceRejected("workbuddy_dispatch_view_required")
        if not isinstance(raw_bundle, dict) or set(raw_bundle) != BUNDLE_FIELDS:
            raise HostEvidenceRejected("host_bundle_fields_not_closed")
        verified = verify_raw_events(
            dispatch_view, raw_bundle["events"],
            broker_verification_key=self.broker_verification_key, clock=self.clock,
        )
        canonical_events = [canonical_event_of(event) for _, event in verified]
        attestation = AdapterAttestation(
            attestation_id="wb-attest-" + secrets.token_hex(8),
            dispatch_id=str(raw_bundle["dispatch_id"]), adapter_id=self.adapter_id,
            raw_bundle_hash=hashlib.sha256(_canonical(raw_bundle)).hexdigest(),
            canonical_event_hashes=tuple(event_hash for event_hash, _ in verified),
            mapping_version=MAPPING_VERSION, signed_at=self.clock().isoformat(),
        )
        return canonical_events, verified, attestation

    def cancel(self, dispatch_id: str) -> bool:
        return False

    def shutdown(self) -> None:
        return None
