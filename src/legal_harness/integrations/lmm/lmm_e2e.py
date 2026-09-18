"""End-to-end integration chain (ROOT07 acceptance run).

Runs the full chain once over a real math-repository checkout at the pinned
ref:

  custody (fingerprint-bound artifacts, P04 evidence ledger)
    → CAS task revision (B02 gate, constructor separation, C05 isolation)
    → real DOCX finalization (DOCUMENT_DELIVERY contract + concurrent
      unique-key convergence)
    → delivery receipt with per-stage math contract check records.

The result is the integration evidence record: both commits, the math run
id, the contract fingerprints, and each stage's outcome with the mirrored
Lean theorem names. Honest boundaries stay single-listed and open: E01 real
data validation, real legal-source review, external-fact truth — never
marked closed by this integration, and no approval/signature/key material
is ever fabricated.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

from .lmm_contracts import (
    ASSESSMENT_COMPLETED_UNPROVEN,
    Finding,
    FindingKind,
    Gate,
    Obs,
    chain_generates_no_court,
    run_chain,
)
from .lmm_custody import CustodyError, CustodyLedger, CustodyStale
from .lmm_document import (
    DeliveryContent,
    converge_revisions,
    render_delivery_docx,
)
from .lmm_revision import (
    REVISED_PENDING,
    REVISED_TERMINAL,
    TaskRevision,
    forbid_opinion_to_judgment,
)
from .lmm_source import MathSubject, resolve_subject

HONEST_BOUNDARIES = {
    "not_closed_by_this_integration": [
        "E01_real_data_validation",
        "legal_source_review_real",
        "truth_of_external_facts",
        "unrestricted_natural_language_or_entire_legal_system",
    ],
    "external_tasks_status": "PRESERVED_NOT_CLOSED_BY_MATH",
    "fabrication_policy": "no approval, signature or key material is ever fabricated",
    "visual_note": (
        "free CJK prose and Word visual semantics do not gain formal "
        "verification status from this integration"
    ),
}


def run_integration_chain(
    state_root: Path,
    output_docx: Path,
    *,
    math_cache_root: Path | None = None,
    document_type: str = "legal_opinion",
) -> dict[str, Any]:
    """Run custody → CAS revision → DOCX finalization → receipt once against
    the pinned math subject. Raises on any failed check; the returned record
    is the evidence JSON payload."""
    stages: dict[str, Any] = {}

    # -- stage 0: resolve the pinned math subject -------------------------
    subject: MathSubject = resolve_subject(math_cache_root)
    # The acceptance chain binds custody to a REAL verified checkout; the
    # offline product asset (H-04) honestly cannot stand in for that.
    if subject.root is None or subject.verification_basis != "checkout_blob_verified":
        from .lmm_source import MathSubjectError

        raise MathSubjectError(
            f"integration_chain_requires_verified_checkout:{subject.verification_basis}"
        )
    stages["subject"] = {
        "math_identity": subject.identity.as_dict(),
        "verification_basis": subject.verification_basis,
        "contract_fingerprints": subject.contract_fingerprints,
        "contract_evidence_status": subject.contract_evidence_status,
        "contract_subject_consistent": subject.contract_subject_consistent,
        "checkout_root": str(subject.root),
        "registered_evidence_runs": [
            str(entry["run_id"]) for entry in subject.registered_evidence
        ],
    }
    identity = subject.identity

    # -- stage 1: custody ---------------------------------------------------
    custody = CustodyLedger(state_root, identity=identity)
    custody.bind_subject(subject.root)
    artifact = custody.receive_artifact(
        "lmm-export-contract",
        f"EXPORT_CONTRACT subject={identity.commit} run={identity.run_id}".encode("utf-8"),
    )
    # P04: accept, duplicate resubmission, conflicting value
    e1 = custody.submit_evidence(1001, "7/10")
    e2 = custody.submit_evidence(1001, "7/10")   # same id, same value: not applied twice
    e3 = custody.submit_evidence(1001, "9/10")   # same id, conflict: not overwritten
    e4 = custody.submit_evidence(1002, "1/5")
    total_with_1001 = custody.evidence_total()
    total_without_1001 = custody.evidence.total_excluding(1001)
    derived = custody.derived_feature_after_exclusion(1001, lambda rows: sorted(str(o.id) for o in rows))
    residue_free = (
        total_with_1001 - total_without_1001 == Obs.of(1001, "7/10").value
        and "1001" not in derived
        and e2["outcome"] == "DUPLICATE_NOT_APPLIED"
        and e3["outcome"] == "CONFLICT_NOT_OVERWRITTEN"
        and e4["outcome"] == "ACCEPTED"
    )
    if not residue_free:
        raise AssertionError("p04_evidence_ledger_residue_check_failed")
    # B07: forwarding under a changed identity is refused, cache invalidated
    changed = type(identity)(
        commit=identity.commit,
        tree=identity.tree,
        lean_toolchain_sha256="0" * 64,
        lake_manifest_sha256=identity.lake_manifest_sha256,
    )
    stale_refused = False
    try:
        custody.forward_artifact("lmm-export-contract", changed)
    except CustodyStale:
        stale_refused = True
    if not stale_refused:
        raise AssertionError("b07_stale_forward_not_refused")
    stages["custody"] = {
        "artifact": artifact,
        "evidence_events": [e1, e2, e3, e4],
        "evidence_total": str(total_with_1001),
        "total_excluding_1001": str(total_without_1001),
        "exclusion_residue_free": residue_free,
        "b07_stale_forward_refused": stale_refused,
        "b07_invalidations": custody.cache.invalidations,
        "mirror": "version_change_invalidates / dedup_no_double_update / "
        "dedup_conflict_not_overwrite / exclusion_no_langer_top",
    }

    # -- stage 2: CAS task revision ----------------------------------------
    incomplete = TaskRevision(
        task_id="T-root07-rev1",
        gate=Gate(stage_ready=True, assessment_complete=False, authority_valid=True),
    )
    pending_record = incomplete.revise()
    if pending_record["status"] != REVISED_PENDING or pending_record["terminal_effect"] is not None:
        raise AssertionError("b02_incomplete_gate_produced_effect")

    unproven = TaskRevision(
        task_id="T-root07-rev2",
        gate=Gate(stage_ready=True, assessment_complete=True, authority_valid=True),
        assessment=ASSESSMENT_COMPLETED_UNPROVEN,
        adverse_label="burden_unmet_for_claimant",
        assumption_ids=[7],
        policy="conditional_repayment_opinion",
        findings=[Finding.established(42), Finding.adverse_effect(42), Finding.lawyer_opinion(7)],
    )
    terminal_record = unproven.revise()
    if terminal_record["declared_adverse_effect"] != "burden_unmet_for_claimant":
        raise AssertionError("b02_adverse_effect_not_declared")
    if not chain_generates_no_court(run_chain("conditional_repayment_opinion", [7])):
        raise AssertionError("c05_chain_emitted_court_act")

    converted = False
    opinion = Finding.lawyer_opinion(7)
    judgment = Finding.court_judgment(7)
    if opinion == judgment:
        raise AssertionError("b02_constructors_collapsed")
    try:
        forbid_opinion_to_judgment(opinion)
    except (TypeError, CustodyError, RuntimeError):
        converted = True
    if not converted:
        raise AssertionError("b02_opinion_convertible_to_judgment")

    stages["cas_revision"] = {
        "incomplete_gate": pending_record,
        "terminal_revision": terminal_record,
        "constructor_separation": {
            "lawyer_opinion_is_court_judgment": opinion == judgment,
            "conversion_attempt_raises": converted,
            "mirror": "opinion_not_judgment",
        },
        "c05": {
            "all_rulings_conditional": all(
                r["kind"] == "conditional" for r in terminal_record["conditional_rulings"]
            ),
            "assumption_ids": [r["assumption_id"] for r in terminal_record["conditional_rulings"]],
            "mirror": "chain_carries_ids / chain_generates_no_court",
        },
    }

    # -- stage 3: concurrent DOCX finalization ------------------------------
    base_doc: tuple[tuple[str, str], ...] = ()
    results: dict[str, Any] = {}
    lock = threading.Lock()

    def revise_concurrently() -> None:
        local = [("matter_id", "ROOT07-E2E"), ("run_context", "concurrent")]
        with lock:
            results.setdefault("revisions", []).append(local)

    threads = [threading.Thread(target=revise_concurrently) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    concurrent_revisions = results["revisions"] + [
        [("matter_id", "ROOT07-E2E-CONFLICT"), ("finalized_by", "rev-B")]
    ]
    convergence = converge_revisions(base_doc, concurrent_revisions)
    rejected = [e for e in convergence["events"] if e["outcome"] == "REJECTED_DUPLICATE_KEY"]
    first_finalization_won = (
        "matter_id",
        "ROOT07-E2E",
    ) in convergence["converged"] and ("finalized_by", "rev-B") in convergence["converged"]
    if not rejected or not first_finalization_won:
        raise AssertionError("concurrent_convergence_first_finalization_not_won")

    rulings = run_chain("conditional_repayment_opinion", [7])
    content = DeliveryContent(
        keyed_fields=convergence["converged"],
        segments=(
            "assumption 7 holds: repayment schedule stands",  # in grammar
            '自由表述含引号"归还"：超出受支持语法',  # quote byte: out of grammar
        ),
    )
    receipt = render_delivery_docx(
        output_docx,
        document_type,
        "ROOT07 跨仓集成验证文书",
        content,
        rulings,
        # H-01: the declared pairing — the first segment carries assumption 7,
        # the second is an ordinary unconditional work segment.
        segment_assumptions=(7, None),
        protected_keys=("internal_working_notes",),
        forbidden_values=(),
    )
    # H-01: read the ACTUAL delivered file back and require every permitted
    # segment in the body — not just the notice and the output hash.
    from docx import Document as _ReadbackDocument

    delivered_text = "\n".join(
        paragraph.text for paragraph in _ReadbackDocument(str(output_docx)).paragraphs
    )
    for segment in content.segments:
        if segment not in delivered_text:
            raise AssertionError(f"delivered_body_missing_segment:{segment[:32]}")
    delivery_check = receipt["document_delivery_check"]
    if delivery_check["unique_keys_hold"] is not True:
        raise AssertionError("document_delivery_unique_keys_lost")
    statuses = {segment["status"] for segment in delivery_check["segment_checks"]}
    expected_statuses = {"FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY", "UNFORMALIZED_DELIVERY"}
    if statuses != expected_statuses:
        raise AssertionError(f"document_delivery_status_split_unexpected:{statuses}")
    if delivery_check["formalization_status"] != "UNFORMALIZED_DELIVERY":
        raise AssertionError("document_delivery_overall_status_not_honest")
    if receipt["docx_final_check"].get("status") != "PASS":
        raise AssertionError(f"final_document_check_reported:{receipt['docx_final_check']}")
    stages["docx_finalization"] = {
        "concurrent_revisions": len(concurrent_revisions),
        "duplicate_key_rejections": len(rejected),
        "reconciled_with_sequential": convergence["reconciled_with_sequential"],
        "unique_keys": convergence["unique_keys"],
        "segment_formalization": sorted(statuses),
        "document_delivery_formalization_status": delivery_check["formalization_status"],
        "docx_output_sha256": receipt["docx_apply"]["output_sha256"],
        "docx_final_check_ok": True,
    }

    # -- stage 4: delivery receipt ------------------------------------------
    return {
        "schema_version": "lmm-integration-evidence/1",
        "task": "ROOT07-PRODUCTION",
        "parent_task": "ROOT07",
        "harness": {
            "repository": "laubeing-droid/legal-harness-repo",
            "commit": _harness_commit(),
        },
        "math": stages["subject"],
        "stages": stages,
        "delivery_receipt": {
            "delivered_artifacts": [
                {
                    "artifact_id": "root07-delivery-docx",
                    "sha256": receipt["docx_apply"]["output_sha256"],
                    "formalization_status": receipt["document_delivery_check"][
                        "formalization_status"
                    ],
                }
            ],
            "contract_check_records": receipt["document_delivery_check"]["law_checks"]
            + receipt["document_delivery_check"]["segment_checks"],
        },
        "honest_boundaries": HONEST_BOUNDARIES,
    }


def _harness_commit() -> str:
    import subprocess

    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unavailable"


def write_integration_evidence(payload: dict[str, Any], target: Path) -> Path:
    from ...runtime.protocol import atomic_write_bytes, canonical_json

    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, canonical_json(payload) + b"\n")
    return target
