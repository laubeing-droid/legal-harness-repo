"""The only production graph compiler: mode, output and open issues to leaf tickets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable

from ..contracts.generated_contracts import ROLE_CONTRACT_HASHES


ROLE_FOR_NODE_TYPE = {
    "issue_frame": "case-conductor",
    "decision_strategy": "case-conductor",
    "material_coverage": "intake-evidence-agent",
    "target_evidence": "intake-evidence-agent",
    "unresolved_law": "legal-research-agent",
    "target_law": "legal-research-agent",
    "recover_law": "legal-research-agent",
    "draft": "drafting-agent",
    "targeted_revision": "drafting-agent",
    "document_check_and_delivery": "drafting-agent",
    "substance_qc": "adversarial-review-agent",
}

CAPABILITY_FOR_NODE_TYPE = {
    "issue_frame": "ISSUE_FRAME",
    "decision_strategy": "DECISION_STRATEGY",
    "material_coverage": "MATERIAL_COVERAGE",
    "target_evidence": "MATERIAL_COVERAGE",
    "unresolved_law": "LEGAL_RESEARCH",
    "target_law": "LEGAL_RESEARCH",
    "recover_law": "LEGAL_RESEARCH",
    "draft": "DRAFTING",
    "targeted_revision": "DRAFTING",
    "document_check_and_delivery": "DOCUMENT_CHECK",
    "substance_qc": "SUBSTANCE_QC",
}


@dataclass(frozen=True)
class GraphNode:
    node_id: str
    node_type: str
    capability: str
    role_id: str
    depends_on: tuple[str, ...]
    issue_ids: tuple[str, ...]
    required_outputs: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "capability": self.capability,
            "role_id": self.role_id,
            "role_contract_hash": ROLE_CONTRACT_HASHES[self.role_id],
            "depends_on": list(self.depends_on),
            "issue_ids": list(self.issue_ids),
            "required_outputs": list(self.required_outputs),
        }


@dataclass(frozen=True)
class CompiledGraph:
    nodes: tuple[GraphNode, ...]
    graph_hash: str
    ir_version: str = "LHRP-1"

    def as_dict(self) -> dict[str, Any]:
        return {"schema_version": "1.0", "graph_hash": self.graph_hash, "nodes": [node.as_dict() for node in self.nodes]}

    def runtime_requirement_profile(self, output_type: str) -> str:
        """Runtime requirement profile id for this graph's output (LHRP-1)."""
        return output_type


class GraphCompiler:
    """Compile one graph without batch projections or legacy aliases."""

    def compile(
        self,
        *,
        work_mode: str,
        output_type: str,
        target_kind: str | None,
        open_issues: Iterable[dict[str, Any]],
        parent_output_type: str | None = None,
        capability_gaps: dict[str, bool] | None = None,
    ) -> CompiledGraph:
        issues = [issue for issue in open_issues if issue.get("status") in {"OPEN", "BLOCKED"}]
        issue_ids = tuple(sorted(str(issue["issue_id"]) for issue in issues))
        rule_ids = tuple(sorted(str(issue["issue_id"]) for issue in issues if issue.get("impact_axis") == "RULE"))
        effective_output = parent_output_type if work_mode == "RECOVER_RUN" else output_type
        if work_mode == "RECOVER_RUN" and not effective_output:
            raise ValueError("recover_parent_output_missing")
        if effective_output not in {"fact_inventory", "legal_research", "material_analysis", "formal_document", "decision_brief"}:
            raise ValueError("graph_output_type_invalid")
        if effective_output == "decision_brief":
            if capability_gaps is None:
                raise ValueError("capability_gaps_required_for_decision_brief")
            if capability_gaps.get("need_draft") or capability_gaps.get("need_document_check"):
                raise ValueError("decision_brief_drafting_forbidden")
            nodes = self._minimal_brief(issue_ids, capability_gaps)
            self._validate(nodes)
            payload = [node.as_dict() for node in nodes]
            graph_hash = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            return CompiledGraph(tuple(nodes), graph_hash, ir_version="LHRP-1")
        if work_mode == "TARGETED_ISSUE":
            nodes = self._targeted(effective_output, target_kind, issue_ids, rule_ids)
        else:
            nodes = self._full_or_recover(effective_output, issue_ids, rule_ids, recover=work_mode == "RECOVER_RUN")
        if effective_output == "formal_document" and not any(
            node.capability == "LEGAL_RESEARCH" for node in nodes
        ):
            raise ValueError("formal_graph_legal_research_required")
        self._validate(nodes)
        payload = [node.as_dict() for node in nodes]
        graph_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return CompiledGraph(tuple(nodes), graph_hash)

    def compile_expansion(
        self,
        *,
        existing_nodes: Iterable[dict[str, Any]],
        approved_tasks: Iterable[dict[str, Any]],
        output_type: str,
    ) -> CompiledGraph:
        """Append complete processing branches for user-approved tasks."""

        if output_type not in {"fact_inventory", "legal_research", "material_analysis", "formal_document"}:
            raise ValueError("expansion_output_type_invalid")

        nodes = [
            GraphNode(
                str(row["node_id"]), str(row["node_type"]), str(row["capability"]),
                str(row["role_id"]), tuple(json.loads(row["depends_on_json"])),
                tuple(json.loads(row["issue_ids_json"])),
                tuple(json.loads(row["required_outputs_json"])),
            )
            for row in existing_nodes
        ]
        known = {node.node_id for node in nodes}
        for task in approved_tasks:
            if set(task) != {"task_id", "description", "source_node_id", "task_kind", "issue_id"}:
                raise ValueError("approved_task_fields_not_closed")
            if task["source_node_id"] not in known:
                raise ValueError("approved_task_source_node_unknown")
            if task["task_kind"] not in {"PROPOSED_TASK", "RULE_ISSUE"}:
                raise ValueError("approved_task_kind_invalid")
            if (task["task_kind"] == "RULE_ISSUE") != isinstance(task["issue_id"], str):
                raise ValueError("approved_task_issue_binding_invalid")
            suffix = hashlib.sha256(
                json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:16]
            prefix = f"approved_task_{suffix}"
            branch_issue_ids = (str(task["issue_id"]),) if task["issue_id"] is not None else ()
            frame_id = f"{prefix}_issue_frame"
            if any(node_id.startswith(f"{prefix}_") for node_id in known):
                raise ValueError("approved_task_node_collision")
            nodes.append(self._node(
                frame_id, "issue_frame", (str(task["source_node_id"]),), branch_issue_ids, ("issue_frame",),
            ))
            known.add(frame_id)
            material_id = f"{prefix}_material_coverage"
            material_output = "material_analysis" if output_type == "material_analysis" else "fact_inventory"
            nodes.append(self._node(material_id, "material_coverage", (frame_id,), branch_issue_ids, (material_output,)))
            known.add(material_id)
            tail = material_id
            if output_type in {"legal_research", "formal_document"} or task["task_kind"] == "RULE_ISSUE":
                research_id = f"{prefix}_unresolved_law"
                nodes.append(self._node(research_id, "unresolved_law", (material_id,), branch_issue_ids, ("legal_research",)))
                known.add(research_id)
                tail = research_id
            if output_type == "formal_document":
                decision_id = f"{prefix}_decision_strategy"
                draft_id = f"{prefix}_draft"
                qc_id = f"{prefix}_substance_qc"
                delivery_id = f"{prefix}_document_check_and_delivery"
                nodes.append(self._node(decision_id, "decision_strategy", (tail,), branch_issue_ids, ("decision_strategy",)))
                nodes.append(self._node(draft_id, "draft", (decision_id, material_id), branch_issue_ids, ("draft",)))
                nodes.append(self._node(qc_id, "substance_qc", (draft_id,), branch_issue_ids, ("defects",)))
                nodes.append(self._node(delivery_id, "document_check_and_delivery", (qc_id,), branch_issue_ids, ("template_fills",)))
                known.update({decision_id, draft_id, qc_id, delivery_id})
            else:
                qc_id = f"{prefix}_substance_qc"
                nodes.append(self._node(qc_id, "substance_qc", (tail,), branch_issue_ids, ("defects",)))
                known.add(qc_id)
        self._validate(nodes)
        payload = [node.as_dict() for node in nodes]
        graph_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return CompiledGraph(tuple(nodes), graph_hash)

    def _minimal_brief(
        self, issue_ids: tuple[str, ...], gaps: dict[str, bool],
    ) -> list[GraphNode]:
        """Minimal on-demand DAG for decision_brief (unified v3 U7).

        need_fact -> material_coverage (intake); need_law -> unresolved_law
        (research); both are independent siblings under issue_frame and run in
        parallel. decision_strategy (conductor) is the single terminal owner.
        No drafting / document check nodes are ever produced.
        """
        nodes = [self._node("issue_frame", "issue_frame", (), issue_ids, ("issue_frame",))]
        inputs: list[str] = ["issue_frame"]
        if gaps.get("need_fact"):
            nodes.append(self._node("brief_facts", "material_coverage", ("issue_frame",), issue_ids, ("fact_inventory",)))
            inputs.append("brief_facts")
        if gaps.get("need_law"):
            nodes.append(self._node("brief_law", "unresolved_law", ("issue_frame",), issue_ids, ("legal_research",)))
            inputs.append("brief_law")
        nodes.append(self._node("decision_strategy", "decision_strategy", tuple(inputs), issue_ids, ("decision_strategy",)))
        return nodes

    def _targeted(
        self, output_type: str, target_kind: str | None, issue_ids: tuple[str, ...], rule_ids: tuple[str, ...]
    ) -> list[GraphNode]:
        if target_kind not in {"issue", "amount", "evidence", "document", "paragraph", "claim"}:
            raise ValueError("target_kind_invalid")
        nodes = [self._node("target_scope", "issue_frame", (), issue_ids, ("target_scope",))]
        tail = "target_scope"
        if output_type in {"fact_inventory", "material_analysis"} or target_kind in {"amount", "evidence"}:
            nodes.append(self._node("target_evidence", "target_evidence", (tail,), issue_ids, (output_type,)))
            tail = "target_evidence"
        if output_type in {"legal_research", "formal_document"} or target_kind in {"issue", "claim"}:
            nodes.append(self._node("target_law", "target_law", (tail,), rule_ids or issue_ids, ("legal_research",)))
            tail = "target_law"
        if output_type == "formal_document":
            if target_kind not in {"document", "paragraph", "claim"}:
                raise ValueError("targeted_formal_target_forbidden")
            nodes.append(self._node("targeted_revision", "targeted_revision", (tail,), issue_ids, ("revised_content",)))
            nodes.append(self._node("substance_qc", "substance_qc", ("targeted_revision",), issue_ids, ("defects",)))
            nodes.append(self._node("document_check_and_delivery", "document_check_and_delivery", ("substance_qc",), issue_ids, ("template_fills",)))
        else:
            nodes.append(self._node("substance_qc", "substance_qc", (tail,), issue_ids, ("defects",)))
        return nodes

    def _full_or_recover(
        self, output_type: str, issue_ids: tuple[str, ...], rule_ids: tuple[str, ...], *, recover: bool
    ) -> list[GraphNode]:
        prefix = "recover_" if recover else ""
        frame_id = f"{prefix}issue_frame"
        nodes = [self._node(frame_id, "issue_frame", (), issue_ids, ("issue_frame",))]
        material_id = f"{prefix}material_coverage"
        material_output = "material_analysis" if output_type == "material_analysis" else "fact_inventory"
        nodes.append(self._node(material_id, "material_coverage", (frame_id,), issue_ids, (material_output,)))
        tail = material_id
        if output_type in {"legal_research", "formal_document"}:
            research_type = "recover_law" if recover else "unresolved_law"
            research_id = research_type
            nodes.append(self._node(research_id, research_type, (material_id,), rule_ids or issue_ids, ("legal_research",)))
            tail = research_id
        if output_type == "formal_document":
            decision_id = f"{prefix}decision_strategy"
            nodes.append(self._node(decision_id, "decision_strategy", (tail,), issue_ids, ("decision_strategy",)))
            draft_id = f"{prefix}draft"
            nodes.append(self._node(draft_id, "draft", (decision_id, material_id), issue_ids, ("draft",)))
            qc_id = f"{prefix}substance_qc"
            nodes.append(self._node(qc_id, "substance_qc", (draft_id,), issue_ids, ("defects",)))
            delivery_id = f"{prefix}document_check_and_delivery"
            nodes.append(self._node(delivery_id, "document_check_and_delivery", (qc_id,), issue_ids, ("template_fills",)))
        else:
            qc_id = f"{prefix}substance_qc"
            nodes.append(self._node(qc_id, "substance_qc", (tail,), issue_ids, ("defects",)))
        return nodes

    @staticmethod
    def _node(
        node_id: str,
        node_type: str,
        depends_on: tuple[str, ...],
        issue_ids: tuple[str, ...],
        required_outputs: tuple[str, ...],
    ) -> GraphNode:
        return GraphNode(
            node_id,
            node_type,
            CAPABILITY_FOR_NODE_TYPE[node_type],
            ROLE_FOR_NODE_TYPE[node_type],
            depends_on,
            issue_ids,
            required_outputs,
        )

    @staticmethod
    def _validate(nodes: list[GraphNode]) -> None:
        ids = {node.node_id for node in nodes}
        if len(ids) != len(nodes) or not nodes:
            raise ValueError("graph_node_identity_invalid")
        seen: set[str] = set()
        for node in nodes:
            if any(dependency not in seen for dependency in node.depends_on):
                raise ValueError(f"graph_dependency_invalid:{node.node_id}")
            if node.role_id != ROLE_FOR_NODE_TYPE[node.node_type]:
                raise ValueError(f"graph_role_binding_invalid:{node.node_id}")
            seen.add(node.node_id)
