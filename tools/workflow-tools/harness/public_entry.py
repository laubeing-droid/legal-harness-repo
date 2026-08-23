#!/usr/bin/env python3
"""The only mechanical Legal Harness entrypoint."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402
from harness.host_adapter import HostAdapterUnavailable  # noqa: E402
from harness.providers import LocalSignedSnapshotProvider  # noqa: E402
from automation_retirement_guard import (  # noqa: E402
    AutomationRetirementRejected,
    enforce_retirement,
)


def _has_link_component(path: Path) -> bool:
    current = path
    while True:
        if current.is_symlink() or bool(getattr(current, "is_junction", lambda: False)()):
            return True
        if current.parent == current:
            return False
        current = current.parent


def state_root() -> Path:
    configured = os.environ.get("LH_LEGAL_STATE_ROOT")
    if configured:
        candidate = Path(configured)
        if not candidate.is_absolute() or _has_link_component(candidate):
            raise ValueError("lh_legal_state_root_not_absolute_regular_path")
        resolved = candidate.resolve()
    else:
        resolved = (Path.home() / ".workbuddy/state/legal-harness").resolve()
    configured_plugin = os.environ.get("WORKBUDDY_PLUGIN_ROOT")
    if configured_plugin and (
        not Path(configured_plugin).is_absolute() or _has_link_component(Path(configured_plugin))
    ):
        raise ValueError("workbuddy_plugin_root_not_absolute_regular_directory")
    plugin_root = Path(configured_plugin).resolve() if configured_plugin else ROOT.resolve()
    if resolved == plugin_root or resolved in plugin_root.parents or plugin_root in resolved.parents:
        raise ValueError("legal_state_root_not_physically_separated")
    return resolved


def material_root() -> Path | None:
    configured = os.environ.get("LH_LEGAL_MATERIAL_ROOT")
    if not configured:
        return None
    candidate = Path(configured)
    if not candidate.is_absolute() or _has_link_component(candidate):
        raise ValueError("lh_legal_material_root_not_absolute_regular_directory")
    return candidate.resolve()


def local_knowledge_provider() -> LocalSignedSnapshotProvider | None:
    configured_root = os.environ.get("LH_KNOWLEDGE_PROVIDER_ROOT")
    configured_key = os.environ.get("LH_KNOWLEDGE_PROVIDER_VERIFY_KEY")
    if not configured_root and not configured_key:
        return None
    if not configured_root or not configured_key:
        return None
    root = Path(configured_root)
    key = Path(configured_key)
    if not root.is_absolute() or not key.is_absolute() or _has_link_component(root) or _has_link_component(key):
        raise ValueError("lh_knowledge_provider_paths_not_absolute_regular")
    return LocalSignedSnapshotProvider(root.resolve(), key.resolve())


def service() -> ApplicationService:
    root = state_root()
    knowledge = local_knowledge_provider()
    application = ApplicationService(
        root, material_root=material_root(), knowledge_provider=knowledge,
        holiday_calendar=knowledge,
    )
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
