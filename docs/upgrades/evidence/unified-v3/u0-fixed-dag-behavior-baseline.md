# U0 Fixed-DAG Behavior Baseline (baseline ac6b044e)

Purpose: record the pre-v2.3 fixed pipeline behavior so U7+ DAG changes are provably
intentional (Behavior Contract changes), not runtime regressions. Legacy Parity (RA-4)
is proven against this baseline before any B-line change.

## GraphCompiler behavior today (fixed pipeline, no capability routing)

Mode → node chains (`graph_compiler.py`, all nodes unconditional):

| Mode | Output | Fixed node chain |
|---|---|---|
| FULL_CASE | fact_inventory | issue_frame → material_coverage → substance_qc |
| FULL_CASE | material_analysis | issue_frame → material_coverage → substance_qc |
| FULL_CASE | legal_research | issue_frame → material_coverage → unresolved_law → substance_qc |
| FULL_CASE | formal_document | issue_frame → material_coverage → unresolved_law → decision_strategy → draft → substance_qc → document_check_and_delivery |
| TARGETED_ISSUE | any | target_scope → (target_evidence?) → (target_law?) → [formal: targeted_revision → substance_qc → document_check_and_delivery | else substance_qc] |
| RECOVER_RUN | parent output | same shape as FULL_CASE with `recover_` prefix and `recover_law` node type |
| FAST_DELIVERY | — | **today compiles like FULL_CASE** (no distinct shape; only interaction_mode differs) |

Constraints enforced at compile time:

- formal output always requires a LEGAL_RESEARCH node (`formal_graph_legal_research_required`)
- node identity/dependency/role-binding validation (`_validate`)
- expansion branches appended per approved task (`compile_expansion`)

## Observations to quantify (recorded qualitatively at U0; benchmark measures in U11)

1. Every run launches material_coverage even when facts already exist in the matter.
2. Every run launches unresolved_law when output is formal, even with a valid
   KnowledgeSnapshot basis.
3. FAST_DELIVERY does not shorten the graph.
4. substance_qc is always a full second review producing a complete opinion channel.
5. document_check_and_delivery is always included for formal output.
6. No artifact reuse: nodes recompute regardless of unchanged basis.
7. No ManualBundle: manual search/read repeats per node.

## Agent count per run (baseline truth)

- fact_inventory / material_analysis: conductor + intake + reviewer = 3 agents
- legal_research: conductor + intake + research + reviewer = 4 agents
- formal_document: conductor + intake + research + drafting + reviewer = 5 agents

## Legacy Parity fixtures

Baseline behavior is pinned by `tests/test_s2_matter_store.py`,
`tests/test_s3_host_adapter.py`, `tests/test_s4_providers.py`,
`tests/test_s6_qc_finalization.py` (179 tests total, all green at baseline).
RA-4 parity = same run/terminal/dispatch/evidence/state/defect/replay results between
legacy importer path and new WorkBuddy adapter + RuntimeEvidenceImporter path for the
same raw event fixtures (U4).

## v2.3 intended deltas (recorded now, implemented only from U7, behind Behavior Contracts)

- decision_brief output type; conductor is terminal owner; no drafting/document_check
- CapabilityResolver: six gap kinds (need_fact/law/strategy/draft/review/document_check)
  drive a minimal DAG; risk no longer expands agent count directly
- FAST_DELIVERY produces a short graph
- artifact reuse via reuse_basis_hash; RECOVER_RUN reopens only defect-affected nodes
- run-level ManualBundle; reviewer defect-only; DeliveryProjection to decision_brief.md
