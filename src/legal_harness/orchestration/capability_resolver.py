"""CapabilityResolver (unified v3 U7, ADR-0004).

Computes exactly the six background capability gaps. Nothing else expands the
DAG; risk only changes reviewer/authorization/formalization handling.
"""

from __future__ import annotations

from typing import Any

GAP_KINDS = ("need_fact", "need_law", "need_strategy", "need_draft", "need_review", "need_document_check")


class CapabilityResolver:
    """Pure function over a closed matter-state snapshot."""

    def resolve(self, *, has_facts: bool, has_law: bool, output_type: str,
                work_mode: str, risk_review_requested: bool = False) -> dict[str, bool]:
        if output_type not in {"fact_inventory", "legal_research", "material_analysis",
                               "formal_document", "decision_brief", "tool_artifact"}:
            raise ValueError("capability_output_type_invalid")
        gaps = {kind: False for kind in GAP_KINDS}
        if output_type == "decision_brief":
            gaps["need_strategy"] = True  # case-conductor is the terminal owner
            gaps["need_fact"] = not has_facts
            gaps["need_law"] = not has_law
            gaps["need_review"] = bool(risk_review_requested)
            # decision_brief must never start drafting or document check
            gaps["need_draft"] = False
            gaps["need_document_check"] = False
        elif output_type == "formal_document":
            gaps.update({
                "need_fact": not has_facts, "need_law": True, "need_strategy": True,
                "need_draft": True, "need_review": True, "need_document_check": True,
            })
        elif output_type == "legal_research":
            gaps["need_law"] = True
            gaps["need_fact"] = not has_facts
        else:  # fact_inventory / material_analysis / tool_artifact
            gaps["need_fact"] = True
        if work_mode == "RECOVER_RUN":
            # recovery reopens only defect-affected nodes (U8 narrows further)
            gaps["need_fact"] = gaps["need_fact"] and not has_facts
        return gaps
