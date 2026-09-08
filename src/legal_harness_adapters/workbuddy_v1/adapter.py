"""WorkBuddy Adapter v1: raw WorkBuddy surface mapped onto LHRP-1 (unified v3 U4).

Owns every WorkBuddy-private concern: host probe receipts, raw event
vocabulary and the raw→canonical mapping. The adapter never imports
MatterStore, QC, Providers, manuals or Finalization; Core duties live in
src/legal_harness.

SPLIT-LOCAL-3: the probe is an informational availability check — no HMAC
key, no five-minute TTL, no whole-tree hashing. When no qualified host is
available the Core proceeds in main-session execution and records the mode
honestly; raw events are verified structurally (sequence, binding, window)
without broker signatures.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from legal_harness.governance.keys import has_link_component
from legal_harness.runtime.protocol import (
    CanonicalRuntimeEvent,
    RuntimePort,
    RuntimeProbeReceipt,
    canonical_json as _canonical,
)
from legal_harness.runtime.evidence import EvidenceRejected

MAPPING_VERSION = "workbuddy-v1"

EVENT_FIELDS = frozenset({
    "schema_version", "event_id", "dispatch_id", "sequence", "event_type", "outcome",
    "role_id", "agent_type", "child_session_id", "ticket_hash", "result_hash",
    "transcript_hash", "observed_at",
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
HOST_PROBE_RECEIPT_PATH = Path("host/host-probe-receipt.json")


class HostAdapterUnavailable(RuntimeError):
    pass


# Backwards-compatible name: one shared evidence taxonomy across raw and
# canonical paths (same class object, not a subclass).
HostEvidenceRejected = EvidenceRejected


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


class WorkBuddyHostAdapter:
    """Availability probe over the optional external host receipt."""

    def __init__(
        self,
        state_root: Path | None = None,
        *,
        executable_path: Path | None = None,
        plugin_root: Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if state_root is None:
            configured = os.environ.get("LH_LEGAL_STATE_ROOT")
            if configured:
                candidate = Path(configured)
                if not candidate.is_absolute() or has_link_component(candidate):
                    raise HostAdapterUnavailable("lh_legal_state_root_not_absolute_regular_path")
                state_root = candidate
            else:
                state_root = Path.home() / ".workbuddy/state/legal-harness"
        self.state_root = state_root.resolve()
        self.probe_path = self.state_root / HOST_PROBE_RECEIPT_PATH
        self.executable_path = (executable_path or _default_workbuddy_executable()).resolve()
        configured_plugin = os.environ.get("WORKBUDDY_PLUGIN_ROOT")
        if configured_plugin:
            configured_path = Path(configured_plugin)
            if not configured_path.is_absolute() or has_link_component(configured_path):
                raise HostAdapterUnavailable("workbuddy_plugin_root_not_absolute_regular_directory")
        self.plugin_root = (
            plugin_root or (Path(configured_plugin) if configured_plugin else _default_plugin_root())
        ).resolve()
        if not self.plugin_root.is_dir() or self.plugin_root.is_symlink():
            raise HostAdapterUnavailable("workbuddy_plugin_root_not_absolute_regular_directory")
        self.clock = clock or (lambda: datetime.now(UTC))

    def probe(self) -> HostProbe:
        """Informational availability check; never a licence to fabricate work."""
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
        if not isinstance(receipt, dict) or receipt.get("schema_version") != "1.0":
            return self._closed("host_probe_receipt_invalid")
        status = receipt.get("status")
        reasons = receipt.get("reasons")
        if status not in {"READY", "CLOSED_BLOCK"} or not isinstance(reasons, list):
            return self._closed("host_probe_receipt_invalid")
        reason_values = tuple(str(value) for value in reasons)
        if status == "READY" and reason_values:
            return self._closed("qualified_host_evidence_incomplete")
        return HostProbe(
            status, receipt.get("build"), receipt.get("executable_hash"),
            reason_values, self._evidence_ref(),
            receipt.get("plugin_root_hash"), receipt.get("release_envelope_hash"),
            receipt.get("installed_tree_sha256"),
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


def verify_raw_events(
    dispatch_view: dict[str, Any], raw_events: Any, *,
    clock: Callable[[], datetime],
) -> list[tuple[str, dict[str, Any]]]:
    """Structurally verify raw WorkBuddy events against a dispatch view.

    Integrity is by binding (dispatch, ticket, role, sequence, time window,
    monotonicity), not by broker signature — the executing session is local.
    """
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
        self, host: WorkBuddyHostAdapter | None, *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.host = host
        self.clock = clock or (lambda: datetime.now(UTC))

    def probe(self) -> RuntimeProbeReceipt:
        if self.host is None:
            raise HostAdapterUnavailable("workbuddy_host_not_composed")
        host_probe = self.host.probe()
        now = self.clock()
        return RuntimeProbeReceipt(
            receipt_id="wb-probe-" + hashlib.sha256(_canonical(host_probe.as_dict())).hexdigest()[:16],
            runtime_kind="workbuddy", status=host_probe.status,
            reasons=tuple(host_probe.reasons), observed_at=now.isoformat(),
            host_identity=host_probe.executable_hash,
            release_envelope_hash=host_probe.release_envelope_hash,
            installed_tree_sha256=host_probe.installed_tree_sha256,
        )

    def verify_and_normalize(
        self, raw_bundle: Any, dispatch_view: dict[str, Any] | None = None,
    ) -> tuple[list[CanonicalRuntimeEvent], list[tuple[str, dict[str, Any]]]]:
        if dispatch_view is None:
            raise HostEvidenceRejected("workbuddy_dispatch_view_required")
        if not isinstance(raw_bundle, dict) or set(raw_bundle) != BUNDLE_FIELDS:
            raise HostEvidenceRejected("host_bundle_fields_not_closed")
        verified = verify_raw_events(
            dispatch_view, raw_bundle["events"], clock=self.clock,
        )
        canonical_events = [canonical_event_of(event) for _, event in verified]
        return canonical_events, verified
