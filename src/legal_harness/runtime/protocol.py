"""LHRP-1 canonical dataclasses and the Runtime Adapter Port."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

PROTOCOL_VERSION = "LHRP-1"

CANONICAL_EVENT_KINDS = (
    "DISPATCH_ACCEPTED", "NODE_STARTED", "NODE_FINISHED", "DISPATCH_CONFIRMED",
    "NODE_FAILED", "NODE_CANCELLED", "DISPATCH_TIMEOUT",
)
CANONICAL_OUTCOMES = ("PASS", "REJECT", "FAIL", "CANCEL", "TIMEOUT", "ERROR")
CANONICAL_RESULT_STATUSES = ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT")
CAS_PROVENANCE_CLASSES = (
    "SANITIZED_SOURCE", "SANITIZED_STRUCTURED_OBJECT", "DERIVED_AGENT_OUTPUT",
    "PUBLIC_KNOWLEDGE", "QC_RECEIPT", "PRIVATE_FORBIDDEN", "UNSANITIZED_LOCAL_ONLY",
    "UNKNOWN",
)


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class RuntimeMetadata:
    adapter_id: str
    adapter_version: str
    runtime_kind: str  # workbuddy | mock
    transport: str
    capabilities: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "adapter_id": self.adapter_id,
            "adapter_version": self.adapter_version, "runtime_kind": self.runtime_kind,
            "protocol_version": PROTOCOL_VERSION, "transport": self.transport,
            "capabilities": list(self.capabilities),
        }


@dataclass(frozen=True)
class RuntimeProbeReceipt:
    receipt_id: str
    runtime_kind: str
    status: str  # READY | CLOSED_BLOCK
    reasons: tuple[str, ...]
    observed_at: str
    expires_at: str
    host_identity: str | None = None
    release_envelope_hash: str | None = None
    installed_tree_sha256: str | None = None

    @property
    def ready(self) -> bool:
        return self.status == "READY"

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "receipt_id": self.receipt_id,
            "runtime_kind": self.runtime_kind, "status": self.status,
            "reasons": list(self.reasons), "observed_at": self.observed_at,
            "expires_at": self.expires_at, "host_identity": self.host_identity,
            "release_envelope_hash": self.release_envelope_hash,
            "installed_tree_sha256": self.installed_tree_sha256,
        }


@dataclass(frozen=True)
class CanonicalDispatchRequest:
    dispatch_id: str
    run_id: str
    node_id: str
    node_type: str
    capability: str
    role_id: str
    role_contract_hash: str
    requirement_profile_id: str
    readable_refs: tuple[str, ...]
    required_outputs: tuple[str, ...]
    issued_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "dispatch_id": self.dispatch_id,
            "run_id": self.run_id, "node_id": self.node_id,
            "node_type": self.node_type, "capability": self.capability,
            "role_id": self.role_id, "role_contract_hash": self.role_contract_hash,
            "requirement_profile_id": self.requirement_profile_id,
            "readable_refs": list(self.readable_refs),
            "required_outputs": list(self.required_outputs),
            "issued_at": self.issued_at,
        }


@dataclass(frozen=True)
class CanonicalRuntimeEvent:
    event_id: str
    dispatch_id: str
    sequence: int
    event_kind: str
    outcome: str
    role_id: str
    child_session_id: str | None
    ticket_hash: str
    result_hash: str | None
    transcript_hash: str | None
    observed_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "event_id": self.event_id,
            "dispatch_id": self.dispatch_id, "sequence": self.sequence,
            "event_kind": self.event_kind, "outcome": self.outcome,
            "role_id": self.role_id, "child_session_id": self.child_session_id,
            "ticket_hash": self.ticket_hash, "result_hash": self.result_hash,
            "transcript_hash": self.transcript_hash, "observed_at": self.observed_at,
        }


@dataclass(frozen=True)
class RuntimeResult:
    dispatch_id: str
    node_id: str
    status: str
    outputs: tuple[dict[str, Any], ...]
    task_plan: dict[str, Any] | None = None
    open_gaps: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "dispatch_id": self.dispatch_id,
            "node_id": self.node_id, "status": self.status,
            "outputs": [dict(output) for output in self.outputs],
            "task_plan": self.task_plan, "open_gaps": list(self.open_gaps),
        }


@dataclass(frozen=True)
class RuntimeOutboundEnvelope:
    envelope_id: str
    dispatch_id: str
    runtime_kind: str
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "envelope_id": self.envelope_id,
            "dispatch_id": self.dispatch_id, "runtime_kind": self.runtime_kind,
            "payload": self.payload,
            "payload_hash": hashlib.sha256(canonical_json(self.payload)).hexdigest(),
        }


@dataclass(frozen=True)
class AdapterAttestation:
    attestation_id: str
    dispatch_id: str
    adapter_id: str
    raw_bundle_hash: str
    canonical_event_hashes: tuple[str, ...]
    mapping_version: str
    signed_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "attestation_id": self.attestation_id,
            "dispatch_id": self.dispatch_id, "adapter_id": self.adapter_id,
            "raw_bundle_hash": self.raw_bundle_hash,
            "canonical_event_hashes": list(self.canonical_event_hashes),
            "mapping_version": self.mapping_version, "signed_at": self.signed_at,
        }


class RuntimePort(ABC):
    """The only way Core talks to a runtime. Adapters implement this port."""

    @abstractmethod
    def metadata(self) -> RuntimeMetadata: ...

    @abstractmethod
    def probe(self) -> RuntimeProbeReceipt: ...

    @abstractmethod
    def encode_dispatch(self, request: CanonicalDispatchRequest) -> RuntimeOutboundEnvelope: ...

    @abstractmethod
    def verify_and_normalize(self, raw_bundle: Any) -> tuple[list[CanonicalRuntimeEvent], list[str], AdapterAttestation]:
        """Map a raw runtime bundle into canonical events + verified hash list + attestation."""

    @abstractmethod
    def cancel(self, dispatch_id: str) -> bool: ...

    @abstractmethod
    def shutdown(self) -> None: ...
