# ADR-0001: Core / Adapter / Target / Provider / Sanitization / Delivery boundaries

Status: Accepted (unified v3 U1) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §5

## Decision

Legal Harness splits into six bounded layers with one allowed dependency direction:

```text
Target → Composition → Application → Orchestration → Domain/State
Adapter → Runtime Protocol (LHRP)
Application → Provider Ports / Manuals / QC / Finalization
RuntimeDispatchService → SanitizationBinding read API
DeliveryProjection → accepted artifacts / QC receipts
```

- **Core** (`src/legal_harness/**`): ApplicationService, MatterStore+CAS state authority,
  GraphCompiler, CapabilityResolver, RuntimeDispatchService, RuntimeEvidenceImporter,
  Providers, Manuals, QC, Finalization, Sanitization (trust/registrar/bindings),
  DeliveryProjection. Core must never import WorkBuddy/DSH private modules.
- **Adapters** (`src/legal_harness_adapters/{mock_v1,workbuddy_v1}`): translate and verify
  runtime evidence only. They never write MatterStore, never create Defects, never sign
  Provider receipts, never own legal rules.
- **Target** (`targets/workbuddy`): composition + host surface assembly only. It owns no
  legal contracts, RoleContracts, Graph, Providers, QC, manuals or Finalization.
- **Providers**: closed-field receipts only; OCR/NER/entity-merge/DPAPI/mapping stay external.
- **Sanitization**: trust root, registration, bindings and the dispatch egress gate live in
  Core; raw values/mapping/original paths/filenames are structurally excluded.
- **Delivery**: projects accepted artifacts into decision_brief / formal staging.

## Consequences

- `tools/workflow-tools/harness/*` become thin forward shims (U5); no second business logic.
- The machine verifier `tools/verify/verify-boundaries.py` enforces import boundaries with an
  explicit shrinking legacy allowlist (`host_adapter.py`, `public_entry.py` until U4/U5).
- Violations fail the Full gate; no warning-level drift.
