# ADR-0004: Behavior v2.3 — capability routing, reuse and delivery projection

Status: Accepted (unified v3 U1/U7–U9) · Date: 2026-08-28 · Authority: 三线合一 v3.0 plan §1.3, §6.5–6.6

## Decision

After Runtime Legacy Parity is sealed (U4), the five agents become an on-demand capability pool:

1. `CapabilityResolver` computes exactly six gaps — `need_fact, need_law, need_strategy,
   need_draft, need_review, need_document_check` — and nothing else expands the DAG.
   Risk changes reviewer/authorization/formalization handling, not agent count.
2. One terminal owner per deliverable: facts→intake-evidence-agent, law→legal-research-agent,
   strategy/评审提纲→case-conductor, formal documents→drafting-agent, OCR/amount/deadline→
   Providers. `adversarial-review-agent` submits locatable defects only (empty list when none)
   and is never a terminal owner.
3. New output `decision_brief` (owner case-conductor, ≤5 first-level key questions, no
   drafting/document_check start).
4. Artifacts carry a minimal `reuse_basis_hash` per scope (FACTS/LAW/STRATEGY/DOCUMENT/QC);
   basis change invalidates only matching scope; `RECOVER_RUN` reopens only defect-affected nodes.
5. Run-level immutable `ManualBundle` (locator, doc hash, section hash, byte range) is reused
   verbatim within a run; no summaries in place of source text.
6. DeliveryProjection separates the internal complete `decision_basis.md` from the
   user-visible projection; passed checks stay silent; anti-redundancy defects are additive
   (`decision_signal_buried`, `duplicate_analysis`, `passed_check_unnecessarily_reported`,
   `agent_output_stitched_without_synthesis`) without weakening existing BLOCKER/planes/formal gates.

## Consequences

- Every DAG change from U7 on needs an explicit Behavior Contract, gold scenario and breaking
  report; parity is no longer the applicable standard.
- Benchmarks (U11) A/B the fixed DAG vs minimal DAG locally; targets are calibration, not law.
