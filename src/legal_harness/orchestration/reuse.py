"""Artifact reuse basis (unified v3 U8, ADR-0004).

Each artifact scope is bound to the real influence basis it depends on. Core
recomputes the current basis from the single state authority; an identical
basis hash means the artifact is reusable, a changed basis invalidates only
that scope's results — never the whole case.
"""

from __future__ import annotations

from typing import Any

from ..runtime.protocol import canonical_hash as _hash

REUSE_SCOPES = ("FACTS", "LAW", "STRATEGY", "DOCUMENT", "QC", "BUSINESS")


class ReuseBasis:
    """Deterministic basis computation per scope from store state."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def compute(self, matter_id: str, run_id: str, scope: str) -> str:
        if scope not in REUSE_SCOPES:
            raise ValueError(f"reuse_scope_invalid:{scope}")
        if scope == "FACTS":
            manifest = self.store._accepted_manifest_record(matter_id)
            basis = {"manifest": manifest and manifest.get("manifest_hash")}
        elif scope == "LAW":
            handle = self.store.knowledge_provider_handle(matter_id)
            basis = {"knowledge_handle": handle}
        elif scope == "STRATEGY":
            basis = {"issues": self.store.issue_ledger(matter_id)}
        elif scope == "DOCUMENT":
            run = self.store.run(run_id)
            basis = {"document_contract_ref": run.get("document_contract_ref")}
        elif scope == "BUSINESS":
            # Route-1 H12: the business influence basis is every current
            # input selection of the matter. A new selection revision
            # invalidates exactly the business-dependent results; unrelated
            # facts/law/strategy work stays reusable.
            selections = self.store.business_selections(matter_id)
            basis = {"selections": sorted(
                (s["business_task_id"], s["revision"], s["snapshot_ref"]) for s in selections
            )}
        else:  # QC
            basis = {"qc_receipts": self.store.qc_receipt_hashes(run_id)}
        return _hash(basis)

    def evaluate(self, matter_id: str, run_id: str, scope: str, prior_basis_hash: str) -> dict[str, Any]:
        current = self.compute(matter_id, run_id, scope)
        return {
            "scope": scope,
            "reusable": bool(prior_basis_hash) and current == prior_basis_hash,
            "current_basis_hash": current,
            "prior_basis_hash": prior_basis_hash,
        }
