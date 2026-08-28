"""RuntimeEvidenceImporter: Core canonical evidence sealing (LHRP-1).

Extracted Core duties of the legacy HostEventImporter: dispatch open-state and
lease verification, canonical event invariant checks, result/transcript/ticket
triangle enforcement, core-sealed host evidence receipt and atomic NodeResult
application. Raw-vocabulary verification and raw→canonical mapping belong to
the adapter, never here.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any, Callable

from .protocol import CANONICAL_EVENT_KINDS, CANONICAL_OUTCOMES, CanonicalRuntimeEvent


class EvidenceRejected(ValueError):
    pass


def _canonical(value: Any) -> bytes:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _aware_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone_aware_datetime_required")
    return value.astimezone(UTC)


def _parse_rfc3339(value: object) -> datetime:
    import re

    text = str(value)
    pattern = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
    if re.fullmatch(pattern, text) is None:
        raise ValueError("rfc3339_datetime_required")
    return _aware_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))


class RuntimeEvidenceImporter:
    def __init__(self, store: Any, *, core_seal_key: bytes, clock: Callable[[], datetime] | None = None) -> None:
        if len(core_seal_key) < 32:
            raise EvidenceRejected("core_seal_key_too_short")
        self.store = store
        self.core_seal_key = core_seal_key
        self.clock = clock or (lambda: datetime.now(UTC))

    def open_dispatch(self, dispatch_id: str, capability_lease: str) -> dict[str, Any]:
        dispatch = self.store.dispatch(dispatch_id)
        if dispatch["state"] not in {
            "DISPATCHED", "EVIDENCE_READY", "REJECTED", "CANCELLED", "TIMED_OUT",
        }:
            raise EvidenceRejected(f"host_dispatch_not_open:{dispatch['state']}")
        expires_at = datetime.fromisoformat(dispatch["expires_at"])
        if dispatch["state"] == "DISPATCHED" and self.clock() > expires_at:
            raise EvidenceRejected("host_result_late")
        try:
            lease_bytes = str(capability_lease).encode("ascii", errors="strict")
        except UnicodeEncodeError as error:
            raise EvidenceRejected("capability_lease_invalid") from error
        lease_hash = hashlib.sha256(lease_bytes).hexdigest()
        if not hmac.compare_digest(lease_hash, dispatch["capability_lease_hash"]):
            raise EvidenceRejected("capability_lease_invalid")
        return dispatch

    def verify_canonical_events(
        self, dispatch: dict[str, Any], events: list[CanonicalRuntimeEvent],
    ) -> None:
        if not events:
            raise EvidenceRejected("canonical_events_missing")
        try:
            dispatch_started_at = _parse_rfc3339(dispatch["created_at"])
            dispatch_expires_at = _parse_rfc3339(dispatch["expires_at"])
            accepted_at = _aware_utc(self.clock())
        except (KeyError, TypeError, ValueError) as error:
            raise EvidenceRejected("host_dispatch_time_invalid") from error
        previous: datetime | None = None
        for index, event in enumerate(events):
            if event.event_kind not in CANONICAL_EVENT_KINDS or event.outcome not in CANONICAL_OUTCOMES:
                raise EvidenceRejected("canonical_event_vocabulary_invalid")
            if event.sequence != index or event.dispatch_id != dispatch["dispatch_id"]:
                raise EvidenceRejected("canonical_event_sequence_invalid")
            if event.ticket_hash != dispatch["ticket_hash"]:
                raise EvidenceRejected("canonical_event_ticket_mismatch")
            if event.role_id != dispatch["role_id"]:
                raise EvidenceRejected("canonical_event_role_binding_invalid")
            try:
                observed_at = _parse_rfc3339(event.observed_at)
            except (TypeError, ValueError) as error:
                raise EvidenceRejected("canonical_event_time_invalid") from error
            if not dispatch_started_at <= observed_at <= dispatch_expires_at or observed_at > accepted_at:
                raise EvidenceRejected("canonical_event_outside_dispatch_window")
            if previous is not None and observed_at <= previous:
                raise EvidenceRejected("canonical_event_time_not_monotonic")
            previous = observed_at

    def record_terminal(
        self, dispatch: dict[str, Any], verified_events: list[tuple[str, dict[str, Any]]],
        *, terminal_state: str, child_session_id: str | None,
    ) -> dict[str, Any]:
        self.store.record_terminal(
            dispatch["dispatch_id"], verified_events,
            terminal_state=terminal_state, child_session_id=child_session_id,
        )
        return {"status": terminal_state, "accepted": False, "dispatch_id": dispatch["dispatch_id"]}

    def accept_canonical(
        self,
        dispatch: dict[str, Any],
        canonical_events: list[CanonicalRuntimeEvent],
        verified_events: list[tuple[str, dict[str, Any]]],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        if dispatch["state"] not in {"DISPATCHED", "EVIDENCE_READY"}:
            raise EvidenceRejected(f"host_dispatch_not_open:{dispatch['state']}")
        final_event = canonical_events[-1]
        result_hash = hashlib.sha256(_canonical(result)).hexdigest()
        if final_event.result_hash != result_hash or not final_event.transcript_hash:
            raise EvidenceRejected("result_transcript_ticket_triangle_invalid")
        self.store.cas.verify(final_event.transcript_hash)
        child_session_id = self._success_child_session(canonical_events)
        if dispatch["state"] == "EVIDENCE_READY":
            evidence = self.store.evidence_for_dispatch(dispatch["dispatch_id"])
            receipt = evidence["receipt"]
            unsigned_receipt = {key: value for key, value in receipt.items() if key != "core_signature"}
            expected_signature = hmac.new(
                self.core_seal_key, _canonical(unsigned_receipt), hashlib.sha256,
            ).hexdigest()
            bindings = (
                evidence["run_id"], evidence["node_id"], evidence["role_id"], evidence["contract_hash"],
                evidence["ticket_hash"], evidence["result_hash"], evidence["transcript_hash"],
                evidence["child_session_id"], receipt.get("host_event_hashes"), evidence["core_signature"],
            )
            expected_bindings = (
                dispatch["run_id"], dispatch["node_id"], dispatch["role_id"], dispatch["role_contract_hash"],
                dispatch["ticket_hash"], result_hash, final_event.transcript_hash, child_session_id,
                [event_hash for event_hash, _ in verified_events], expected_signature,
            )
            if bindings != expected_bindings:
                raise EvidenceRejected("sealed_host_evidence_binding_invalid")
            accepted = self.store.apply_node_result(
                dispatch["run_id"], result, host_evidence_id=receipt["receipt_id"],
            )
            return {"status": "ACCEPTED", "accepted": True, "receipt": receipt, "result": accepted, "resumed": True}
        receipt_without_signature = {
            "schema_version": "1.0", "receipt_id": "evidence-" + secrets.token_hex(16),
            "run_id": dispatch["run_id"], "node_id": dispatch["node_id"], "role_id": dispatch["role_id"],
            "contract_hash": dispatch["role_contract_hash"], "ticket_hash": dispatch["ticket_hash"],
            "result_hash": result_hash, "transcript_hash": final_event.transcript_hash,
            "host_event_hashes": [event_hash for event_hash, _ in verified_events],
            "child_session_id": child_session_id, "issued_by": "LegalHarnessHostBroker",
            "issued_at": self.clock().isoformat(),
        }
        receipt = receipt_without_signature | {
            "core_signature": hmac.new(
                self.core_seal_key, _canonical(receipt_without_signature), hashlib.sha256,
            ).hexdigest()
        }
        try:
            self.store.seal_evidence(dispatch["dispatch_id"], verified_events, receipt)
        except sqlite3.IntegrityError as error:
            raise EvidenceRejected("host_evidence_replay_or_session_reuse") from error
        accepted = self.store.apply_node_result(
            dispatch["run_id"], result, host_evidence_id=receipt["receipt_id"],
        )
        return {"status": "ACCEPTED", "accepted": True, "receipt": receipt, "result": accepted}

    @staticmethod
    def _success_child_session(events: list[CanonicalRuntimeEvent]) -> str:
        required = {
            event.event_kind: event.child_session_id
            for event in events
            if event.event_kind in {"NODE_STARTED", "NODE_FINISHED", "DISPATCH_CONFIRMED"}
        }
        sessions = [
            required.get(kind) for kind in ("NODE_STARTED", "NODE_FINISHED", "DISPATCH_CONFIRMED")
        ]
        if any(not isinstance(session, str) or not session.strip() for session in sessions):
            raise EvidenceRejected("success_child_session_missing")
        if len(set(sessions)) != 1:
            raise EvidenceRejected("success_child_session_changed")
        return str(sessions[0])
