"""Artifact reuse basis (unified v3 U8, ADR-0004).

Each artifact scope is bound to the real influence basis it depends on. Core
recomputes the current basis from the single state authority; an identical
basis hash means the artifact is reusable, a changed basis invalidates only
that scope's results — never the whole case.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

REUSE_SCOPES = ("FACTS", "LAW", "STRATEGY", "DOCUMENT", "QC")


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),
    ).hexdigest()


class ReuseBasis:
    """Deterministic basis computation per scope from store state."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def compute(self, matter_id: str, run_id: str, scope: str) -> str:
        if scope not in REUSE_SCOPES:
            raise ValueError(f"reuse_scope_invalid:{scope}")
        if scope == "FACTS":
            manifest = self.store._accepted_manifest_record(matter_id)
            artifacts = self.store.artifact_links_for_run(run_id)
            basis = {"manifest": manifest and manifest.get("manifest_hash"), "fact_artifacts": artifacts}
        elif scope == "LAW":
            handle = self.store.knowledge_provider_handle(matter_id)
            basis = {"knowledge_handle": handle}
        elif scope == "STRATEGY":
            basis = {"issues": self.store.issue_ledger(matter_id)}
        elif scope == "DOCUMENT":
            run = self.store.run(run_id)
            basis = {"document_contract_ref": run.get("document_contract_ref")}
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
