"""Synthetic-only Mock Adapter implementing the LHRP-1 Runtime Port.

Hard rule: the Mock is admitted only for BENCHMARK / CONFORMANCE / REPLAY /
UNIT TEST scopes. Using it on a real production task fails closed. It holds no
legal rules, no state and no host identity; every event it emits is synthetic
and HMAC-signed with a caller-supplied conformance key.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime
from typing import Any

from legal_harness.runtime.protocol import (
    PROTOCOL_VERSION,
    AdapterAttestation,
    CanonicalDispatchRequest,
    CanonicalRuntimeEvent,
    RuntimeMetadata,
    RuntimeOutboundEnvelope,
    RuntimePort,
    RuntimeProbeReceipt,
    RuntimeResult,
)
from legal_harness.runtime.evidence import EvidenceRejected

MOCK_ALLOWED_SCOPES = frozenset({"BENCHMARK", "CONFORMANCE", "REPLAY", "UNIT_TEST"})

MOCK_RAW_BUNDLE_FIELDS = frozenset({"schema_version", "dispatch_id", "capability_lease", "events"})
MOCK_RAW_EVENT_FIELDS = frozenset({
    "schema_version", "event_id", "dispatch_id", "sequence", "kind", "event_type", "outcome",
    "role_id", "child_session_id", "ticket_hash", "result_hash", "transcript_hash",
    "observed_at", "mock_signature",
})
MOCK_RAW_KINDS = frozenset({
    "mock.pre_dispatch", "mock.node_start", "mock.node_finish",
    "mock.node_confirm", "mock.node_fail", "mock.node_cancel", "mock.dispatch_timeout",
})
KIND_TO_CANONICAL = {
    "mock.pre_dispatch": "DISPATCH_ACCEPTED",
    "mock.node_start": "NODE_STARTED",
    "mock.node_finish": "NODE_FINISHED",
    "mock.node_confirm": "DISPATCH_CONFIRMED",
    "mock.node_fail": "NODE_FAILED",
    "mock.node_cancel": "NODE_CANCELLED",
    "mock.dispatch_timeout": "DISPATCH_TIMEOUT",
}


def mock_canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


class MockAdapterRejected(EvidenceRejected):
    """Mock rejections share the Core evidence taxonomy (fail closed)."""


class MockAdapter(RuntimePort):
    adapter_id = "mock-v1"

    def __init__(self, *, scope: str, verify_key: bytes, clock: Any = None) -> None:
        if scope not in MOCK_ALLOWED_SCOPES:
            raise MockAdapterRejected(
                f"mock_scope_forbidden:{scope}:allowed={sorted(MOCK_ALLOWED_SCOPES)}"
            )
        if len(verify_key) < 32:
            raise MockAdapterRejected("mock_verify_key_too_short")
        self.scope = scope
        self.verify_key = verify_key
        self.clock = clock or (lambda: datetime.now(UTC))

    # -- port surface -------------------------------------------------

    def metadata(self) -> RuntimeMetadata:
        return RuntimeMetadata(
            adapter_id=self.adapter_id, adapter_version="1.0.0",
            runtime_kind="mock", transport="in-process",
            capabilities=("dispatch", "events", "cancel", "attestation"),
        )

    def probe(self) -> RuntimeProbeReceipt:
        now = self.clock()
        return RuntimeProbeReceipt(
            receipt_id="mock-probe-" + secrets.token_hex(8), runtime_kind="mock",
            status="READY", reasons=(), observed_at=now.isoformat(),
            expires_at=(now.replace(year=now.year + 1)).isoformat(),
        )

    def encode_dispatch(self, request: CanonicalDispatchRequest) -> RuntimeOutboundEnvelope:
        payload = {
            "dispatch_request": request.as_dict(),
            "leaf_simulation": {"network_access": False, "spawn_agents": False},
        }
        return RuntimeOutboundEnvelope(
            envelope_id="mock-envelope-" + secrets.token_hex(8),
            dispatch_id=request.dispatch_id, runtime_kind="mock", payload=payload,
        )

    def verify_and_normalize(
        self, raw_bundle: Any,
    ) -> tuple[list[CanonicalRuntimeEvent], list[tuple[str, dict[str, Any]]], AdapterAttestation]:
        if not isinstance(raw_bundle, dict) or set(raw_bundle) != MOCK_RAW_BUNDLE_FIELDS:
            raise MockAdapterRejected("mock_bundle_fields_not_closed")
        verified: list[tuple[str, dict[str, Any]]] = []
        canonical_events: list[CanonicalRuntimeEvent] = []
        previous_observed: str | None = None
        for index, event in enumerate(raw_bundle["events"]):
            if not isinstance(event, dict) or set(event) != MOCK_RAW_EVENT_FIELDS:
                raise MockAdapterRejected("mock_event_fields_not_closed")
            unsigned = {key: value for key, value in event.items() if key != "mock_signature"}
            expected = hmac.new(self.verify_key, mock_canonical(unsigned), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(str(event["mock_signature"]), expected):
                raise MockAdapterRejected("mock_event_signature_invalid")
            if event["kind"] not in MOCK_RAW_KINDS:
                raise MockAdapterRejected("mock_event_kind_invalid")
            if event["sequence"] != index or event["dispatch_id"] != raw_bundle["dispatch_id"]:
                raise MockAdapterRejected("mock_event_sequence_invalid")
            if previous_observed is not None and str(event["observed_at"]) <= previous_observed:
                raise MockAdapterRejected("mock_event_time_not_monotonic")
            previous_observed = str(event["observed_at"])
            event_hash = hashlib.sha256(mock_canonical(event)).hexdigest()
            verified.append((event_hash, event))
            canonical_events.append(CanonicalRuntimeEvent(
                event_id=str(event["event_id"]), dispatch_id=str(event["dispatch_id"]),
                sequence=int(event["sequence"]), event_kind=KIND_TO_CANONICAL[str(event["kind"])],
                outcome=str(event["outcome"]), role_id=str(event["role_id"]),
                child_session_id=event["child_session_id"], ticket_hash=str(event["ticket_hash"]),
                result_hash=event["result_hash"], transcript_hash=event["transcript_hash"],
                observed_at=str(event["observed_at"]),
            ))
        attestation = AdapterAttestation(
            attestation_id="mock-attest-" + secrets.token_hex(8),
            dispatch_id=str(raw_bundle["dispatch_id"]), adapter_id=self.adapter_id,
            raw_bundle_hash=hashlib.sha256(mock_canonical(raw_bundle)).hexdigest(),
            canonical_event_hashes=tuple(event_hash for event_hash, _ in verified),
            mapping_version="mock-v1", signed_at=self.clock().isoformat(),
        )
        return canonical_events, verified, attestation

    def cancel(self, dispatch_id: str) -> bool:
        return True

    def shutdown(self) -> None:
        return None


def build_mock_success_bundle(
    dispatch: dict[str, Any], result: dict[str, Any], verify_key: bytes, *,
    transcript_hash: str, session: str = "mock-session", clock: Any = None,
) -> dict[str, Any]:
    """Build one signed synthetic success bundle for a dispatch built by Core."""
    now = (clock or (lambda: datetime.now(UTC)))()
    ticket = dispatch["ticket"]
    result_hash = hashlib.sha256(mock_canonical(result)).hexdigest()
    kinds = ("mock.pre_dispatch", "mock.node_start", "mock.node_finish", "mock.node_confirm")
    events: list[dict[str, Any]] = []
    for sequence, kind in enumerate(kinds):
        unsigned: dict[str, Any] = {
            "schema_version": "1.0",
            "event_id": f"mock-event-{dispatch['dispatch_id']}-{sequence}",
            "dispatch_id": dispatch["dispatch_id"], "sequence": sequence, "kind": kind,
            "event_type": kind,
            "outcome": "PASS", "role_id": ticket["role_id"],
            "child_session_id": session if sequence > 0 else None,
            "ticket_hash": dispatch["ticket_hash"],
            "result_hash": result_hash if sequence == 3 else None,
            "transcript_hash": transcript_hash if sequence == 3 else None,
            "observed_at": (now + __import__("datetime").timedelta(seconds=sequence)).isoformat(),
        }
        events.append(unsigned | {
            "mock_signature": hmac.new(verify_key, mock_canonical(unsigned), hashlib.sha256).hexdigest(),
        })
    return {
        "schema_version": "1.0", "dispatch_id": dispatch["dispatch_id"],
        "capability_lease": dispatch["capability_lease"], "events": events,
    }


def build_mock_result(store: Any, node: dict[str, Any]) -> dict[str, Any]:
    artifact = str(store.cas.put_bytes(
        f"mock output:{node['node_id']}".encode("utf-8"),
    )["sha256"])
    required_outputs = json.loads(str(node["required_outputs_json"]))
    return {
        "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
        "role_contract_hash": node["role_contract_hash"], "artifacts": [],
        "outputs": [{"output_kind": kind, "artifact_sha256": artifact} for kind in required_outputs],
        "claims": [],
        "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
        "open_gaps": [],
    }
