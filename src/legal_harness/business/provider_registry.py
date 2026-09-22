"""Explicit provider method registry for the harness W surface (0b freeze).

The bridge (01) resolves a frozen method name to its bound callable through
this registry — a closed dict, never getattr-on-arbitrary-names. This dict is
only the provider=harness subset; the authoritative method list and its count
are registered by 01/总控 against the contract draft, so no number is repeated
here.
"""

from __future__ import annotations

from typing import Any, Callable

from .units import HarnessUnits


def _units(name: str) -> Callable[[HarnessUnits], Callable[..., Any]]:
    def _resolve(units: HarnessUnits) -> Callable[..., Any]:
        return getattr(units, name)  # closed set below; never caller-controlled
    return _resolve


# method name -> HarnessUnits bound method name (write commands + reads)
HARNESS_PROVIDER_METHODS: dict[str, str] = {
    # W05 materials
    "harness.propose_materials": "propose_materials",
    "harness.decide_materials": "decide_materials",
    "harness.withdraw_material": "withdraw_material",
    # IFC-2 facts / issues / links / reviews
    "harness.save_fact": "save_fact",
    "harness.save_issue": "save_issue",
    "harness.link_case_objects": "link_case_objects",
    "harness.query_case_objects": "query_case_objects",
    "harness.start_review_round": "start_review_round",
    "harness.save_case_note": "save_case_note",
    "harness.export_chronology": "export_chronology",
    # B05 law-check snapshots (02 card §02-4): append-only versioned ledger
    "harness.save_law_check_snapshot": "save_law_check_snapshot",
    "harness.read_law_check_snapshot": "read_law_check_snapshot",
    # W08 lifecycle
    "harness.create_matter": "create_matter",
    "harness.transition_matter": "transition_matter",
    "harness.save_procedure_event": "save_procedure_event",
    "harness.save_meeting": "save_meeting",
    "harness.save_preservation": "save_preservation",
    # W09 contacts
    "contacts.upsert": "contacts_upsert",
    "contacts.search": "contacts_search",
    "contacts.check_conflicts": "contacts_check_conflicts",
    "contacts.decide_conflict": "contacts_decide_conflict",
    # W10/W11/W12
    "harness.apply_workflow": "apply_workflow",
    "harness.select_playbook": "select_playbook",
    "harness.read_playbook": "read_playbook",
    "harness.record_deviation": "record_deviation",
    "harness.propose_improvement": "propose_improvement",
    "harness.decide_improvement": "decide_improvement",
    "harness.activate_improvement": "activate_improvement",
    "harness.rollback_improvement": "rollback_improvement",
    # W13
    "harness.review_contract": "review_contract",
    "harness.apply_contract_revision": "apply_contract_revision",
    # W14 templates
    "templates.register": "register_template",
    "templates.render": "render_template",
    "templates.save_answers": "save_answers",
    # W15a
    "harness.record_communication": "record_communication",
    "harness.link_communication": "link_communication",
    # W15b
    "harness.record_execution_item": "record_execution_item",
    "harness.transition_execution": "transition_execution",
    # W15c
    "harness.prepare_archive": "prepare_archive",
    "harness.commit_archive": "commit_archive",
    "harness.authorize_disposal": "authorize_disposal",
    # W15d
    "harness.upsert_advisory_item": "upsert_advisory_item",
    "harness.decide_law_change_impact": "decide_law_change_impact",
    # W15e
    "harness.build_portfolio_report": "build_portfolio_report",
    "harness.export_portfolio_report": "export_portfolio_report",
    # W15f time / billing
    "harness.record_time": "record_time",
    "harness.attribute_time": "attribute_time",
    "harness.freeze_calibration_dataset": "freeze_calibration_dataset",
    "harness.activate_calibration": "activate_calibration",
    "harness.save_quote": "save_quote",
    "harness.issue_bill": "issue_bill",
    "harness.record_payment": "record_payment",
    # IFC-1 reads + events
    "calendar.list": "calendar_list",
    "tasks.list": "tasks_list",
    "tasks.decide": "tasks_decide",
    "events.poll": "events_poll",
    "harness.dispatches": "list_dispatches",
    # host settings
    "settings.migrate": "settings_migrate",
    # W25 audit
    "audit.read": "audit_read",
    "audit.verify": "audit_verify",
    "audit.export": "audit_export",
    # W15f work events + forecasts
    "harness.record_work_event": "record_work_event",
    "harness.complete_forecast": "complete_forecast",
    "harness.refit_forecast": "refit_forecast",
    # machine decisions
    "harness.record_machine_decision": "record_machine_decision",
}

# Methods owned by the composed ApplicationService (main chain / formal /
# business root). The bridge calls these directly on the service instance;
# they are listed here so the harness-side surface stays enumerable.
SERVICE_PROVIDER_METHODS: dict[str, str] = {
    "harness.accept_host_result": "accept_host_result",
    "harness.evaluate_qc": "evaluate_qc",
    "harness.prepare_formal": "prepare_formal",
    "harness.commit_formal": "commit_formal",
    "harness.dispatch_business_task": "dispatch_business_task",
}


class MethodNotWhitelisted(LookupError):
    """Raised for any method outside the frozen harness provider surface."""

    def __init__(self, method: str) -> None:
        super().__init__(f"method_not_whitelisted:{method}")
        self.method = method


def resolve_provider_method(method: str, units: HarnessUnits) -> Callable[..., Any]:
    """Bind a frozen method name to its HarnessUnits implementation.

    Bridge-side policy (method-policy.json) is checked by the bridge; this
    registry is the harness-side whitelist and refuses everything else.
    """
    attribute = HARNESS_PROVIDER_METHODS.get(method)
    if attribute is None:
        raise MethodNotWhitelisted(method)
    return getattr(units, attribute)
