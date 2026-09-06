"""LHRP-1 canonical dataclasses and the Runtime Adapter Port."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

PROTOCOL_VERSION = "LHRP-1"

CANONICAL_EVENT_KINDS = (
    "DISPATCH_ACCEPTED", "NODE_STARTED", "NODE_FINISHED", "DISPATCH_CONFIRMED",
    "NODE_FAILED", "NODE_CANCELLED", "DISPATCH_TIMEOUT",
)
# NODE_CANCELLED/DISPATCH_TIMEOUT have no reachable raw producer today; they stay
# as fail-closed vocabulary for host events the broker may lawfully deliver.

CANONICAL_OUTCOMES = ("PASS", "REJECT", "FAIL", "CANCEL", "TIMEOUT", "ERROR")
CAS_PROVENANCE_CLASSES = (
    "SANITIZED_SOURCE", "SANITIZED_STRUCTURED_OBJECT", "DERIVED_AGENT_OUTPUT",
    "PUBLIC_KNOWLEDGE", "QC_RECEIPT", "PRIVATE_FORBIDDEN", "UNSANITIZED_LOCAL_ONLY",
    "UNKNOWN",
)


def canonical_json(value: Any) -> bytes:
    # Core canonical form. governance.activation_controller.canonical is the same
    # bytes plus a trailing newline (ledger format); never merge them silently.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


# --- Shared integrity primitives (D-line consolidation) ---------------------
# These are the single authoritative implementations; per-module copies were
# removed in the 2026-09-06 dedup wave. Error semantics stay at the call site.


def sha256_hex(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_hex(canonical_json(value))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def parse_utc(value: object) -> datetime:
    """Parse RFC3339-ish timestamps, tolerating a trailing Z like the legacy inline form."""
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def receipt_hmac(key: bytes, unsigned_payload: Any) -> str:
    return hmac.new(key, canonical_json(unsigned_payload), hashlib.sha256).hexdigest()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    staging = path.parent
    staging.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=path.name + "-", suffix=".tmp", dir=staging)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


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


class RuntimePort(ABC):
    """The only way Core talks to a runtime. Adapters implement this port."""

    @abstractmethod
    def probe(self) -> RuntimeProbeReceipt: ...

    @abstractmethod
    def verify_and_normalize(self, raw_bundle: Any) -> tuple[list[CanonicalRuntimeEvent], list[str]]:
        """Map a raw runtime bundle into canonical events + verified hash list."""
