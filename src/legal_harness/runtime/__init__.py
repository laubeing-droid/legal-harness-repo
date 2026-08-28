"""Legal Harness Core runtime package (LHRP-1).

Runtime-neutral contracts and services. This package must never import
WorkBuddy/DSH private modules (enforced by tools/verify/verify-boundaries.py).
"""

from .errors import RuntimeErrorCode
from .protocol import (
    AdapterAttestation,
    CanonicalDispatchRequest,
    CanonicalRuntimeEvent,
    RuntimeMetadata,
    RuntimeOutboundEnvelope,
    RuntimePort,
    RuntimeProbeReceipt,
    RuntimeResult,
)
from .dispatch import RuntimeDispatchService
from .evidence import RuntimeEvidenceImporter

__all__ = [
    "RuntimeErrorCode",
    "RuntimePort",
    "RuntimeMetadata",
    "RuntimeProbeReceipt",
    "CanonicalDispatchRequest",
    "CanonicalRuntimeEvent",
    "RuntimeResult",
    "RuntimeOutboundEnvelope",
    "AdapterAttestation",
    "RuntimeDispatchService",
    "RuntimeEvidenceImporter",
]
