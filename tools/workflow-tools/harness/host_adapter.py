"""Fail-closed WorkBuddy adapter and Core host-event evidence importer."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .generated_contracts import ROLE_CONTRACT_HASHES
from .matter_store import MatterStore, _canonical, _hash


ROOT = Path(__file__).resolve().parents[3]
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


class HostEvidenceRejected(ValueError):
    pass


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
            plugin_root or (Path(configured_plugin) if configured_plugin else ROOT)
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


class HostDispatchBroker:
    """Core-side dispatch/ticket boundary; external broker transport is supplied in S7."""

    def __init__(self, store: MatterStore, adapter: WorkBuddyHostAdapter, *, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.adapter = adapter
        self.clock = clock or (lambda: datetime.now(UTC))

    def prepare(self, run_id: str, node_id: str, *, input_refs: list[str]) -> dict[str, Any]:
        probe = self.adapter.require_ready()
        run = self.store.run(run_id)
        knowledge_provider_handle = self.store.knowledge_provider_handle(run["matter_id"])
        if knowledge_provider_handle is not None and knowledge_provider_handle not in input_refs:
            input_refs = [*input_refs, knowledge_provider_handle]
        node = next((value for value in self.store.nodes(run_id) if value["node_id"] == node_id), None)
        if node is None:
            raise KeyError(f"node_not_found:{node_id}")
        if node["role_id"] not in ROLE_CONTRACT_HASHES:
            raise ValueError("host_dispatch_role_not_registered")
        lease = secrets.token_hex(32)
        dispatch_id = "dispatch-" + secrets.token_hex(16)
        policy_source = self._tool_policy(node["role_id"])
        leaf_policy = {
            "schema_version": "1.0", "role_id": node["role_id"],
            "allowed_tools": policy_source["allowed"], "denied_tools": policy_source["denied"],
            "readable_refs": input_refs, "writable_root": f"broker://leaf-output/{dispatch_id}",
            "network_access": False, "spawn_agents": False,
        }
        leaf_policy_hash = str(self.store.cas.put_bytes(_canonical(leaf_policy))["sha256"])
        ticket = {
            "schema_version": "1.0", "ticket_id": "ticket-" + secrets.token_hex(16),
            "run_id": run_id, "node_id": node_id, "node_type": node["node_type"],
            "capability": node["capability"], "role_id": node["role_id"],
            "role_contract_hash": node["role_contract_hash"], "input_refs": input_refs,
            "required_outputs": json.loads(node["required_outputs_json"]),
            "allowed_tools": policy_source["allowed"], "leaf_policy_ref": f"cas://{leaf_policy_hash}",
            "knowledge_provider_handle": knowledge_provider_handle,
            "status": "dispatched",
        }
        ticket_hash = _hash(ticket)
        expires_at = (self.clock() + timedelta(minutes=30)).isoformat()
        self.store.register_host_dispatch({
            "dispatch_id": dispatch_id, "run_id": run_id, "node_id": node_id,
            "role_id": node["role_id"], "role_contract_hash": node["role_contract_hash"],
            "ticket_hash": ticket_hash, "leaf_policy_hash": leaf_policy_hash,
            "capability_lease_hash": hashlib.sha256(lease.encode("ascii")).hexdigest(),
            "ticket": ticket, "expires_at": expires_at,
        })
        return {
            "schema_version": "1.0", "dispatch_id": dispatch_id, "ticket": ticket,
            "ticket_hash": ticket_hash, "capability_lease": lease, "expires_at": expires_at,
            "leaf_policy": leaf_policy, "host_probe": probe.as_dict(),
        }

    @staticmethod
    def _tool_policy(role_id: str) -> dict[str, list[str]]:
        policy = json.loads((ROOT / "rules/generated/role-tool-policy.json").read_text(encoding="utf-8"))
        return {
            "allowed": list(policy["roles"][role_id]["allowed"]),
            "denied": list(policy["roles"][role_id]["denied"]),
        }


class HostEventImporter:
    """Verify broker-authenticated host events, seal evidence, then atomically consume NodeResult."""

    def __init__(
        self, store: MatterStore, *, broker_verification_key: bytes, core_seal_key: bytes,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if len(broker_verification_key) < 32 or len(core_seal_key) < 32:
            raise ValueError("host_key_too_short")
        self.store = store
        self.broker_verification_key = broker_verification_key
        self.core_seal_key = core_seal_key
        self.clock = clock or (lambda: datetime.now(UTC))

    def accept(self, bundle: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or set(bundle) != BUNDLE_FIELDS or bundle.get("schema_version") != "1.0":
            raise HostEvidenceRejected("host_bundle_fields_not_closed")
        dispatch = self.store.host_dispatch(str(bundle["dispatch_id"]))
        if dispatch["state"] not in {
            "DISPATCHED", "EVIDENCE_READY", "REJECTED", "CANCELLED", "TIMED_OUT",
        }:
            raise HostEvidenceRejected(f"host_dispatch_not_open:{dispatch['state']}")
        expires_at = datetime.fromisoformat(dispatch["expires_at"])
        if dispatch["state"] == "DISPATCHED" and self.clock() > expires_at:
            raise HostEvidenceRejected("host_result_late")
        try:
            lease_bytes = str(bundle["capability_lease"]).encode("ascii", errors="strict")
        except UnicodeEncodeError as error:
            raise HostEvidenceRejected("capability_lease_invalid") from error
        lease_hash = hashlib.sha256(lease_bytes).hexdigest()
        if not hmac.compare_digest(lease_hash, dispatch["capability_lease_hash"]):
            raise HostEvidenceRejected("capability_lease_invalid")
        events = self._verify_events(dispatch, bundle["events"])
        sequence = tuple((event[1]["event_type"], event[1]["outcome"]) for event in events)
        child_session_id = self._child_session(events)
        if sequence != SUCCESS_SEQUENCE:
            terminal = self._terminal_state(sequence)
            self.store.record_host_terminal(
                dispatch["dispatch_id"], events, terminal_state=terminal, child_session_id=child_session_id,
            )
            return {"status": terminal, "accepted": False, "dispatch_id": dispatch["dispatch_id"]}
        if dispatch["state"] not in {"DISPATCHED", "EVIDENCE_READY"}:
            raise HostEvidenceRejected(f"host_dispatch_not_open:{dispatch['state']}")
        child_session_id = self._success_child_session(events)
        result_hash = _hash(result)
        final_event = events[-1][1]
        if final_event["result_hash"] != result_hash or not final_event["transcript_hash"]:
            raise HostEvidenceRejected("result_transcript_ticket_triangle_invalid")
        self.store.cas.verify(final_event["transcript_hash"])
        event_hashes = [event_hash for event_hash, _ in events]
        if dispatch["state"] == "EVIDENCE_READY":
            evidence = self.store.host_evidence_for_dispatch(dispatch["dispatch_id"])
            receipt = evidence["receipt"]
            unsigned_receipt = {key: value for key, value in receipt.items() if key != "core_signature"}
            expected_signature = hmac.new(self.core_seal_key, _canonical(unsigned_receipt), hashlib.sha256).hexdigest()
            bindings = (
                evidence["run_id"], evidence["node_id"], evidence["role_id"], evidence["contract_hash"],
                evidence["ticket_hash"], evidence["result_hash"], evidence["transcript_hash"],
                evidence["child_session_id"], receipt.get("host_event_hashes"), evidence["core_signature"],
            )
            expected_bindings = (
                dispatch["run_id"], dispatch["node_id"], dispatch["role_id"], dispatch["role_contract_hash"],
                dispatch["ticket_hash"], result_hash, final_event["transcript_hash"], child_session_id,
                event_hashes, expected_signature,
            )
            if bindings != expected_bindings:
                raise HostEvidenceRejected("sealed_host_evidence_binding_invalid")
            accepted = self.store.apply_node_result_to_matter(
                dispatch["run_id"], result, host_evidence_id=receipt["receipt_id"],
            )
            return {"status": "ACCEPTED", "accepted": True, "receipt": receipt, "result": accepted, "resumed": True}
        receipt_without_signature = {
            "schema_version": "1.0", "receipt_id": "evidence-" + secrets.token_hex(16),
            "run_id": dispatch["run_id"], "node_id": dispatch["node_id"], "role_id": dispatch["role_id"],
            "contract_hash": dispatch["role_contract_hash"], "ticket_hash": dispatch["ticket_hash"],
            "result_hash": result_hash, "transcript_hash": final_event["transcript_hash"],
            "host_event_hashes": event_hashes,
            "child_session_id": child_session_id, "issued_by": "LegalHarnessHostBroker",
            "issued_at": self.clock().isoformat(),
        }
        receipt = receipt_without_signature | {
            "core_signature": hmac.new(self.core_seal_key, _canonical(receipt_without_signature), hashlib.sha256).hexdigest()
        }
        try:
            self.store.seal_host_evidence(dispatch["dispatch_id"], events, receipt)
        except sqlite3.IntegrityError as error:
            raise HostEvidenceRejected("host_evidence_replay_or_session_reuse") from error
        accepted = self.store.apply_node_result_to_matter(
            dispatch["run_id"], result, host_evidence_id=receipt["receipt_id"],
        )
        return {"status": "ACCEPTED", "accepted": True, "receipt": receipt, "result": accepted}

    def _verify_events(self, dispatch: dict[str, Any], raw_events: Any) -> list[tuple[str, dict[str, Any]]]:
        if not isinstance(raw_events, list) or not raw_events:
            raise HostEvidenceRejected("host_events_missing")
        try:
            dispatch_started_at = _parse_rfc3339(dispatch["created_at"])
            dispatch_expires_at = _parse_rfc3339(dispatch["expires_at"])
            accepted_at = _aware_utc(self.clock())
        except (KeyError, TypeError, ValueError) as error:
            raise HostEvidenceRejected("host_dispatch_time_invalid") from error
        verified: list[tuple[str, dict[str, Any]]] = []
        previous_observed_at: datetime | None = None
        for index, event in enumerate(raw_events):
            if not isinstance(event, dict) or set(event) != EVENT_FIELDS or event.get("schema_version") != "1.0":
                raise HostEvidenceRejected("host_event_fields_not_closed")
            unsigned = {key: value for key, value in event.items() if key != "broker_signature"}
            expected_signature = hmac.new(self.broker_verification_key, _canonical(unsigned), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(str(event["broker_signature"]), expected_signature):
                raise HostEvidenceRejected("host_event_signature_invalid")
            if event["sequence"] != index or event["dispatch_id"] != dispatch["dispatch_id"]:
                raise HostEvidenceRejected("host_event_sequence_invalid")
            if event["ticket_hash"] != dispatch["ticket_hash"]:
                raise HostEvidenceRejected("host_event_ticket_mismatch")
            if event["role_id"] != dispatch["role_id"] or event["agent_type"] != dispatch["role_id"]:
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

    @staticmethod
    def _child_session(events: list[tuple[str, dict[str, Any]]]) -> str | None:
        sessions = {event["child_session_id"] for _, event in events if event["child_session_id"] is not None}
        if len(sessions) > 1:
            raise HostEvidenceRejected("child_session_changed")
        return next(iter(sessions), None)

    @staticmethod
    def _success_child_session(events: list[tuple[str, dict[str, Any]]]) -> str:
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

    @staticmethod
    def _terminal_state(sequence: tuple[tuple[str, str], ...]) -> str:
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


def _default_workbuddy_executable() -> Path:
    if os.environ.get("ProgramFiles"):
        program_files = Path(os.environ["ProgramFiles"])
    else:
        program_files = Path(os.environ.get("SystemDrive", "C:")) / "Program Files"
    return program_files / "WorkBuddy" / "WorkBuddy.exe"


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
