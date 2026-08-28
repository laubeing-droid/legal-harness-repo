"""Stable runtime error taxonomy shared by Core and every adapter (LHRP-1)."""

from __future__ import annotations

from enum import Enum


class RuntimeErrorCode(str, Enum):
    ADAPTER_UNAVAILABLE = "ADAPTER_UNAVAILABLE"
    PROBE_FAILED = "PROBE_FAILED"
    CAPABILITY_DOWNGRADE = "CAPABILITY_DOWNGRADE"
    TICKET_INVALID = "TICKET_INVALID"
    LEASE_EXPIRED = "LEASE_EXPIRED"
    EVENT_SEQUENCE_INVALID = "EVENT_SEQUENCE_INVALID"
    RESULT_TRIANGLE_INVALID = "RESULT_TRIANGLE_INVALID"
    TRANSCRIPT_UNVERIFIED = "TRANSCRIPT_UNVERIFIED"
    ROLE_BINDING_INVALID = "ROLE_BINDING_INVALID"
    TRANSPORT_ERROR = "TRANSPORT_ERROR"
    EGRESS_GATE_REJECTED = "EGRESS_GATE_REJECTED"
    CANCELLATION_UNSUPPORTED = "CANCELLATION_UNSUPPORTED"


class RuntimeError_(RuntimeError):
    """Runtime failure carrying a stable taxonomy code."""

    def __init__(self, code: RuntimeErrorCode, detail: str) -> None:
        super().__init__(f"{code.value}:{detail}")
        self.code = code
        self.detail = detail
