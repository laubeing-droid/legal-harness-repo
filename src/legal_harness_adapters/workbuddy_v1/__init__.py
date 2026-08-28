"""WorkBuddy Adapter v1 (LHRP-1). Raw surface only — no state ownership."""

from .adapter import (
    BUNDLE_FIELDS,
    EVENT_FIELDS,
    HOST_PROBE_BOOLEAN_FIELDS,
    HOST_PROBE_MAX_TTL,
    HOST_PROBE_RECEIPT_FIELDS,
    HOST_PROBE_RECEIPT_PATH,
    SUCCESS_SEQUENCE,
    HostAdapterUnavailable,
    HostEvidenceRejected,
    HostProbe,
    WorkBuddyAdapter,
    WorkBuddyHostAdapter,
    canonical_event_of,
    child_session_of,
    hash_installer_v1_tree,
    hash_plugin_tree,
    load_protected_key,
    success_child_session_of,
    terminal_state_of,
    verify_raw_events,
)

__all__ = [
    "BUNDLE_FIELDS", "EVENT_FIELDS", "HOST_PROBE_BOOLEAN_FIELDS", "HOST_PROBE_MAX_TTL",
    "HOST_PROBE_RECEIPT_FIELDS", "HOST_PROBE_RECEIPT_PATH", "SUCCESS_SEQUENCE",
    "HostAdapterUnavailable", "HostEvidenceRejected", "HostProbe",
    "WorkBuddyAdapter", "WorkBuddyHostAdapter", "canonical_event_of",
    "child_session_of", "hash_installer_v1_tree", "hash_plugin_tree",
    "load_protected_key", "success_child_session_of", "terminal_state_of",
    "verify_raw_events",
]
