# U0 Raw-Material Egress Inventory (baseline ac6b044e)

Scope: where raw material, original paths/filenames, or mapping could today reach an
Agent-readable ref, Observer/Activity record, or host transcript. This is the S-line
gap list closed by U6/U10; frozen at baseline.

## 1. Current material flow

| Step | Location | Raw exposure today |
|---|---|---|
| Ingest | `providers.py` `MaterialManifestBuilder` + `MATERIAL_INGEST` operation | Material manifest is built from `LH_LEGAL_MATERIAL_ROOT`; manifest refs are CAS hashes; raw bytes are NOT copied into CAS. But there is **no sanitized-only provenance**: any registered segment is dispatchable |
| Dispatch | `host_adapter.py` `HostDispatchBroker.prepare` — `input_refs` copied from `MatterStore.node_input_refs` | No provenance filter: an `UNSANITIZED` segment ref would be included if registered |
| Activity/Observer | `MatterStore.record_activity`, ObservationEvent schema | Closed-field already; but no egress-reason-code for material classes |
| Transcript | host events carry only `transcript_hash` (CAS) | Transcript content itself is opaque to Core; acceptable, but no gate prevents dispatching raw-derived outputs into a transcript-visible ref |

## 2. Missing controls (to be built — S-1…S-5)

1. No `SanitizationBinding` concept: MatterStore cannot distinguish
   `SANITIZED_SOURCE / UNSANITIZED_LOCAL_ONLY / PRIVATE_FORBIDDEN` provenance.
2. No registration entry point for `legal-cn-anonymizer` signed SanitizedBundles
   (no `REGISTER_SANITIZED_BUNDLE` provider operation, no trust root, no signature check).
3. No final egress gate in `HostDispatchBroker.prepare`: readable refs are assembled
   before any sanitization check (this file is the U2/U6 `RuntimeDispatchService` hard-gate site).
4. `MATERIAL_INGEST` is accepted as a normal provider operation with external-model
   dispatch eligibility identical to other segments.
5. No `EXTERNAL_SIGNED_PRIVACY_RECEIPT` mode in `finalization.py` (only inline
   `forbidden_values` handling exists today).
6. `formal_document` preparation currently receives real `forbidden_values` from the
   caller (inline mode) — retained only as INLINE mode after U10.

## 3. Verified safe today (no change needed)

- Observer events are closed-field enums (`rules/contracts/observation-event.schema.json`),
  verified by `tests/test_s5_manuals_observer.py`.
- CAS artifacts are hash-addressed; no original filenames stored.
- Transcript hashes only; raw transcripts never enter state.

## 4. Egress gate placement decision (v3.0 ruling)

The hard gate belongs to Core `RuntimeDispatchService` (successor of `HostDispatchBroker`),
executed **before** readable refs / NodeTicket / canonical dispatch request are constructed.
The legacy `host_adapter.HostDispatchBroker` path is converted to a shim that must pass
through the same gate; direct legacy callers cannot bypass (S-4 negative tests).
