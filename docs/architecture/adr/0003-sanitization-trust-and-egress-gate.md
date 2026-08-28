# ADR-0003: Sanitization trust, binding and the dispatch egress hard gate

Status: Accepted (unified v3 U1/U6) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §1.2, §6.3, §6.4

## Decision

1. The Harness never sanitizes. `legal-cn-anonymizer` produces signed SanitizedBundles;
   its exact public schemas are byte-copied under `rules/contracts/external/legal-anonymizer/`
   and pinned by `rules/contracts/external-contract-lock.json` (manual edits fail the gate).
2. Registration chain (fail-closed order): safe bundle-root-relative path resolution →
   exact schema/lock/trust verification → signer/revocation/validity → signature over
   canonical JSON → sanitized artifact hashes → required review/invariants → closed-field
   private deny scan → sanitized-only CAS import → Core-built MaterialsManifest →
   structured object cross-binding → atomic SanitizationBinding → run snapshot gate.
3. `SanitizationBinding` closed fields only; raw value / mapping / original path /
   original filename cannot be represented.
4. CAS provenance enum: `SANITIZED_SOURCE, SANITIZED_STRUCTURED_OBJECT, DERIVED_AGENT_OUTPUT,
   PUBLIC_KNOWLEDGE, QC_RECEIPT, PRIVATE_FORBIDDEN, UNSANITIZED_LOCAL_ONLY, UNKNOWN`.
   `RuntimeDispatchService` selects only allowed subsets per node requirement profile,
   **before** constructing readable refs / NodeTicket / canonical dispatch request. All
   adapters and the legacy broker shim route through this one gate.
5. raw `MATERIAL_INGEST` stays historically compatible but is `UNSANITIZED_LOCAL_ONLY`
   and has no external-model dispatch eligibility.
6. Formal sanitized workflow requires an external signed privacy receipt plus the
   Word/WPS visual receipt; the Harness never receives real forbidden values.

## Consequences

- Negative tests: bad signature, revoked signer, schema drift, path traversal, reparse,
  TOCTOU, mapping leak, raw/unknown provenance refs, receipt replay, adapter ref widening,
  CAS transaction failure — all must fail closed (U6).
- Observer/Activity records carry only enums/hashes/counts/reason codes.
