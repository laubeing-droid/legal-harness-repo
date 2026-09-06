"""Legal Harness Core runtime package (LHRP-1).

Runtime-neutral contracts and services. This package must never import
WorkBuddy/DSH private modules (enforced by tools/verify/verify-boundaries.py).
"""

from .protocol import (
    CanonicalDispatchRequest,
    CanonicalRuntimeEvent,
    RuntimePort,
    RuntimeProbeReceipt,
)
from .dispatch import RuntimeDispatchService
from .evidence import RuntimeEvidenceImporter

__all__ = [
    "RuntimePort",
    "RuntimeProbeReceipt",
    "CanonicalDispatchRequest",
    "CanonicalRuntimeEvent",
    "RuntimeDispatchService",
    "RuntimeEvidenceImporter",
]
