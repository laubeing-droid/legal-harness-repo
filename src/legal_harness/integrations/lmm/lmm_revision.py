"""CAS task revision under the B02 readiness gate (ROOT07 task 2).

A task revision may only produce a terminal legal effect when all three
gates hold (``stage_ready``/``assessment_complete``/``authority_valid`` —
mirror of ``FullMath.Burden.Gate``/``terminal``/``terminalEffect``). Any
false gate forces the revision to PENDING with no terminal effect at all
(``no_terminal_when_incomplete``/``incomplete_no_terminal_effect``).

An assessment that completes without proof declares an adverse effect for
the failing party — a declared effect, never a historical negation of the
fact (``unproven_declares_adverse``). The independent fact state carries
the original finding untouched.

A lawyer's conditional opinion and a court judgment are different
constructors and never convert into each other (``opinion_not_judgment``);
the revision engine emits conditional conclusions carrying their
assumption ids and never court acts (C05, ``DomainChains.lean``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .lmm_contracts import (
    ASSESSMENT_COMPLETED_MET,
    ASSESSMENT_COMPLETED_UNPROVEN,
    ASSESSMENT_INCOMPLETE,
    CondRuling,
    Finding,
    FindingKind,
    Gate,
    adverse_of,
    chain_carries_ids,
    chain_generates_no_court,
    run_chain,
    terminal_effect,
)


class RevisionRefused(RuntimeError):
    pass


REVISED_PENDING = "PENDING"
REVISED_TERMINAL = "TERMINAL_EFFECT_RECORDED"


@dataclass
class TaskRevision:
    """One CAS task revision: gates in, at most one effect out."""

    task_id: str
    gate: Gate
    assessment: str = ASSESSMENT_INCOMPLETE
    adverse_label: str = ""
    findings: list[Finding] = field(default_factory=list)
    assumption_ids: list[int] = field(default_factory=list)
    policy: str = ""

    def revise(self) -> dict[str, Any]:
        """Apply the revision under the B02 gate. Returns the revision record
        that custody/receipt layers must store verbatim."""
        effect = terminal_effect(self.gate, {"task_id": self.task_id})
        if effect is None:
            return {
                "task_id": self.task_id,
                "status": REVISED_PENDING,
                "gate": {
                    "stage_ready": self.gate.stage_ready,
                    "assessment_complete": self.gate.assessment_complete,
                    "authority_valid": self.gate.authority_valid,
                },
                "terminal_effect": None,
                "mirror": "incomplete_no_terminal_effect",
            }

        adverse = adverse_of(self.assessment, self.adverse_label)
        if self.assessment == ASSESSMENT_INCOMPLETE:
            raise RevisionRefused("assessment_incomplete_blocks_terminal_b02")
        if self.assessment == ASSESSMENT_COMPLETED_UNPROVEN and adverse is None:
            raise RevisionRefused("unproven_assessment_requires_adverse_label")

        rulings = run_chain(self.policy, self.assumption_ids) if self.policy else []
        if rulings:
            if not chain_carries_ids(self.policy, self.assumption_ids, rulings):
                raise RevisionRefused("c05_ruling_missing_assumption_id")
            if not chain_generates_no_court(rulings):
                raise RevisionRefused("c05_engine_emitted_court_act")

        return {
            "task_id": self.task_id,
            "status": REVISED_TERMINAL,
            "gate": {
                "stage_ready": self.gate.stage_ready,
                "assessment_complete": self.gate.assessment_complete,
                "authority_valid": self.gate.authority_valid,
            },
            "assessment": self.assessment,
            "declared_adverse_effect": adverse,
            "adverse_semantics": (
                "declared_effect_not_historical_negation"
                if adverse is not None
                else None
            ),
            "conditional_rulings": [
                {
                    "kind": r.kind,
                    "assumption_id": r.assumption_id,
                    "conclusion": r.conclusion,
                }
                for r in rulings
            ],
            "findings": [f.as_dict() for f in self.findings],
            "mirror": (
                "no_terminal_when_incomplete/unproven_declares_adverse/"
                "chain_carries_ids/chain_generates_no_court"
            ),
        }


def record_finding(findings: list[Finding], finding: Finding) -> None:
    """Append a finding to the independent fact state. Original findings
    survive any legal consequence computed on top of them."""
    findings.append(finding)


def forbid_opinion_to_judgment(finding: Finding) -> None:
    """Guard mirroring ``opinion_not_judgment``: any attempt to treat a
    lawyer's conditional opinion as (or convert it into) a court judgment —
    or to erase the constructor boundary between any two finding kinds —
    raises. The engine has no conversion path."""
    if finding.kind in (FindingKind.LAWYER_OPINION, FindingKind.COURT_JUDGMENT):
        finding.as_court_judgment()  # always raises
    raise RevisionRefused("finding_constructor_conversion_forbidden")
