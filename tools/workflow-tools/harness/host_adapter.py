"""Thin compatibility shim over the WorkBuddy adapter and Core runtime (unified v3 U4).

All WorkBuddy-private logic lives in src/legal_harness_adapters/workbuddy_v1;
Core duties live in src/legal_harness/runtime. This module only imports and
forwards; it holds no second business logic and never falls back silently.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable

from legal_harness.runtime import RuntimeDispatchService, RuntimeEvidenceImporter
from legal_harness_adapters.workbuddy_v1 import (  # noqa: F401  (re-exports)
    BUNDLE_FIELDS,
    EVENT_FIELDS,
    HOST_PROBE_RECEIPT_PATH,
    HostAdapterUnavailable,
    HostEvidenceRejected,
    HostProbe,
    SUCCESS_SEQUENCE,
    WorkBuddyAdapter,
    WorkBuddyHostAdapter,
    child_session_of,
    terminal_state_of,
)


class HostDispatchBroker:
    """Legacy shim over the Core RuntimeDispatchService (unified v3 U2).

    Core dispatch construction lives in src/legal_harness/runtime/dispatch.py.
    SPLIT-LOCAL-3: dispatch works in both execution modes — when a qualified
    host is present the probe receipt is attached; otherwise the prepared
    dispatch order is fulfilled by the main session and that mode is recorded.
    """

    def __init__(self, store, adapter: WorkBuddyHostAdapter, *, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.adapter = adapter
        self.clock = clock or (lambda: datetime.now(UTC))
        # sanitization egress gate: provenance is resolved from the single state authority
        self._core = RuntimeDispatchService(store, clock=clock, provenance_resolver=store.provenance_of)

    def prepare(self, run_id: str, node_id: str, *, input_refs: list[str]) -> dict[str, Any]:
        probe = self.adapter.probe()
        response = self._core.prepare(run_id, node_id, input_refs=input_refs, probe_dict=probe.as_dict())
        # legacy wire shape: exact host-dispatch surface without LHRP extras
        return {
            key: value for key, value in response.items()
            if key not in {"protocol_version", "canonical_request"}
        }


class HostEventImporter:
    """Legacy shim: raw bundle in, evidence receipt out (unified v3 U4).

    Raw verification and raw→canonical mapping run inside the WorkBuddy
    adapter; dispatch state, lease, canonical invariants, triangle and result
    application run inside the Core RuntimeEvidenceImporter. No secret keys.
    """

    def __init__(self, store, *, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.clock = clock or (lambda: datetime.now(UTC))
        self._core = RuntimeEvidenceImporter(store, clock=self.clock)
        self._workbuddy = WorkBuddyAdapter(None, clock=self.clock)

    def accept(self, bundle: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or set(bundle) != BUNDLE_FIELDS or bundle.get("schema_version") != "1.0":
            raise HostEvidenceRejected("host_bundle_fields_not_closed")
        dispatch = self._core.open_dispatch(str(bundle["dispatch_id"]), str(bundle["capability_lease"]))
        canonical_events, verified = self._workbuddy.verify_and_normalize(
            bundle, dispatch_view=dispatch,
        )
        self._core.verify_canonical_events(dispatch, canonical_events)
        sequence = tuple((event[1]["event_type"], event[1]["outcome"]) for event in verified)
        if sequence != SUCCESS_SEQUENCE:
            terminal = terminal_state_of(sequence)
            child_session_id = child_session_of(verified)
            return self._core.record_terminal(
                dispatch, verified, terminal_state=terminal, child_session_id=child_session_id,
            )
        return self._core.accept_canonical(dispatch, canonical_events, verified, result)
