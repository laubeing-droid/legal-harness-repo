# ADR-0002: Legal Harness Runtime Protocol (LHRP) and Runtime Adapter Port

Status: Accepted (unified v3 U1/U2) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §6.2

## Decision

Core talks to every runtime through one port:

```text
metadata() / probe() / encode_dispatch(canonical_request) /
verify_and_normalize(raw_bundle) / cancel(dispatch_id) / shutdown()
```

Canonical contracts (`rules/contracts/runtime/*.schema.json`): RuntimeMetadata,
RuntimeProbeReceipt, CapabilityRegistry, RequirementProfile, CanonicalDispatchRequest,
RuntimeOutboundEnvelope, CanonicalRuntimeEvent, RuntimeResult, AdapterAttestation, and the
stable runtime-error taxonomy.

- WorkBuddy raw vocabulary (`PreToolUse/SubagentStart/...`, host probe receipts, HMAC broker
  signatures) is isolated in `rules/contracts/adapters/workbuddy-v1/*.schema.json` and may
  only be mapped by the WorkBuddy adapter into canonical events, with an AdapterAttestation
  binding raw bundle → canonical event set.
- `HostDispatchBroker` Core duties move to `RuntimeDispatchService`; `HostEventImporter`
  Core duties move to `RuntimeEvidenceImporter`. The old classes remain as shims.
- Mock Adapter v1 is synthetic-only and admitted solely for
  BENCHMARK/CONFORMANCE/REPLAY/UNIT TEST; using it on a real task fails closed.
- Both adapters pass the same shared conformance suite (U3).

## Consequences

- Legacy Parity (RA-4) is proven on the raw→canonical path before any behavior change.
- Capability downgrade, ticket/lease/role/result/transcript mismatches and event replay are
  conformance-level failures, not warnings.
