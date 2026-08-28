#!/usr/bin/env python3
"""The only mechanical Legal Harness entrypoint — thin WorkBuddy Target wrapper.

All environment resolution and composition live in targets/workbuddy/composition.py;
this file forwards the closed command surface and owns only the automation
retirement guard (a public-entry concern) and argument dispatch.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(REPO_ROOT))

from targets.workbuddy.composition import build_application  # noqa: E402
from targets.workbuddy.composition import (  # noqa: E402,F401  (compat re-exports)
    local_knowledge_provider,
    material_root,
    state_root,
)
from harness.host_adapter import HostAdapterUnavailable  # noqa: E402
from automation_retirement_guard import (  # noqa: E402
    AutomationRetirementRejected,
    enforce_retirement,
)


def service():
    application = build_application()
    try:
        receipt = enforce_retirement()
    except AutomationRetirementRejected as error:
        application.store.record_activity(
            "automation_retirement_rejected", {"reason": str(error)},
        )
        raise ValueError("retired_automation_guard_violation") from None
    application.store.record_activity("automation_retirement_verified", receipt)
    return application


def execute_public(request: dict[str, Any]) -> dict[str, Any]:
    return service().start(request)


def host_unavailable_result() -> dict[str, Any]:
    return {
        "schema_version": "1.0", "entrypoint": "legal-harness",
        "status": "CLOSED_BLOCK", "reason": "no_qualified_workbuddy_host",
        "production_ready": False, "formal_legal_conclusion": False,
    }


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    commands = value.add_mutually_exclusive_group(required=True)
    commands.add_argument("--request-json", type=Path)
    commands.add_argument("--register-sanitized-bundle-json", type=Path)
    commands.add_argument("--record-external-privacy-receipt-json", type=Path)
    commands.add_argument("--task-plan-decision-json", type=Path)
    commands.add_argument("--host-event-bundle", type=Path)
    commands.add_argument("--human-decision-receipt-json", type=Path)
    commands.add_argument("--incident-signal-json", type=Path)
    commands.add_argument("--accept-defect-gap-json", type=Path)
    commands.add_argument("--qc-json", type=Path)
    commands.add_argument("--finalize-nonformal-json", type=Path)
    commands.add_argument("--prepare-formal-json", type=Path)
    commands.add_argument("--commit-formal-json", type=Path)
    commands.add_argument("--next-run")
    commands.add_argument("--status-run")
    commands.add_argument("--advance-run")
    commands.add_argument("--preflight", action="store_true")
    commands.add_argument("--production-readiness", action="store_true")
    commands.add_argument("--search-manuals-json", type=Path)
    commands.add_argument("--read-manual-section-json", type=Path)
    value.add_argument("--result-json", type=Path)
    return value


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.request_json:
            result = execute_public(json.loads(args.request_json.read_text(encoding="utf-8")))
        elif args.record_external_privacy_receipt_json:
            request = json.loads(args.record_external_privacy_receipt_json.read_text(encoding="utf-8"))
            result = service().finalization.accept_external_privacy_receipt(
                request["run_id"], request["receipt"],
            )
        elif args.register_sanitized_bundle_json:
            from legal_harness.sanitization.registrar import register_sanitized_bundle

            request = json.loads(args.register_sanitized_bundle_json.read_text(encoding="utf-8"))
            result = register_sanitized_bundle(service().store, request) | {"schema_version": "1.0"}
        elif args.task_plan_decision_json:
            result = service().decide_task_plan(
                json.loads(args.task_plan_decision_json.read_text(encoding="utf-8")),
            )
        elif args.host_event_bundle:
            if not args.result_json:
                raise ValueError("result_json_required")
            result = service().accept_host_result(
                json.loads(args.host_event_bundle.read_text(encoding="utf-8")),
                json.loads(args.result_json.read_text(encoding="utf-8")),
            )
        elif args.human_decision_receipt_json:
            result = service().record_human_decision(
                json.loads(args.human_decision_receipt_json.read_text(encoding="utf-8")),
            )
        elif args.incident_signal_json:
            result = service().record_incident(
                json.loads(args.incident_signal_json.read_text(encoding="utf-8")),
            )
        elif args.accept_defect_gap_json:
            result = service().accept_defect_gap(
                json.loads(args.accept_defect_gap_json.read_text(encoding="utf-8")),
            )
        elif args.qc_json:
            result = service().evaluate_qc(json.loads(args.qc_json.read_text(encoding="utf-8")))
        elif args.finalize_nonformal_json:
            result = service().finalize_nonformal(
                json.loads(args.finalize_nonformal_json.read_text(encoding="utf-8")),
            )
        elif args.prepare_formal_json:
            result = service().prepare_formal(
                json.loads(args.prepare_formal_json.read_text(encoding="utf-8")),
            )
        elif args.commit_formal_json:
            result = service().commit_formal(
                json.loads(args.commit_formal_json.read_text(encoding="utf-8")),
            )
        elif args.next_run:
            result = service().next_dispatch(args.next_run)
        elif args.status_run:
            result = service().status(args.status_run)
        elif args.advance_run:
            result = service().advance(args.advance_run)
        elif args.production_readiness:
            result = service().production_readiness()
        elif args.search_manuals_json:
            request = json.loads(args.search_manuals_json.read_text(encoding="utf-8"))
            result = service().manuals.search(
                request["query"], budget=request["budget"],
                business_area=request.get("business_area"),
            )
        elif args.read_manual_section_json:
            result = service().manuals.read_section(
                json.loads(args.read_manual_section_json.read_text(encoding="utf-8")),
            )
        else:
            result = host_unavailable_result()
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result.get("status") in {
            "PASS", "CLOSED_BLOCK", "ACCEPTED", "NEEDS_TASK_DECISION", "NEEDS_VISUAL_INSPECTION",
        } else 1
    except HostAdapterUnavailable:
        print(json.dumps(host_unavailable_result(), ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"status": "FAIL", "error": str(error)}, ensure_ascii=False, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
