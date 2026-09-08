#!/usr/bin/env python3
"""Verify S3 exact-agent host boundary with an informational host probe.

SPLIT-LOCAL-3: the probe is an availability check, not a licence gate. A
missing/corrupt host receipt reports CLOSED_BLOCK honestly and the run
proceeds in main-session execution mode; raw events are verified by binding
(sequence, ticket, role, time window, monotonicity), never by signature.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tools/workflow-tools/harness"
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT / "src"))

from harness.application_service import ApplicationService  # noqa: E402
from harness.host_adapter import WorkBuddyHostAdapter  # noqa: E402


RETIRED = ("agent_result.py", "execution.py", "preflight.py", "trace_importer.py")
FORBIDDEN_BACKING = ("CLAUDE_SESSION_ID", "harness_dispatch_token", "explicit_host_session", "general-purpose")
SURFACES = (
    HARNESS / "public_entry.py", HARNESS / "application_service.py", HARNESS / "host_adapter.py",
    HARNESS / "matter_store.py", ROOT / "commands/legal-harness.md",
    ROOT / "skills/legal-harness/ENTRY_CONTRACT.md",
)


def confirm_initial(plan: dict[str, object]) -> dict[str, object]:
    decided_at = datetime.now(UTC)
    unsigned: dict[str, object] = {
        "schema_version": "1.0",
        "receipt_id": "s3-verifier-initial-decision",
        "plan_id": plan["plan_id"],
        "matter_id": plan["matter_id"],
        "run_id": plan["source_run_id"],
        "plan_revision": plan["plan_revision"],
        "graph_revision": plan["graph_revision"],
        "proposed_tasks_hash": plan["proposed_tasks_hash"],
        "decision": "CONFIRM_INITIAL",
        "revised_tasks": [],
        "user_message_hash": hashlib.sha256(b"s3 verifier confirms initial task plan").hexdigest(),
        "user_subject": "s3-verifier-user",
        "nonce": "s3-verifier-task-plan-nonce",
        "decided_at": decided_at.isoformat(),
        "expires_at": (decided_at + timedelta(minutes=10)).isoformat(),
    }
    canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return unsigned | {"decision_sha256": hashlib.sha256(canonical).hexdigest()}


def request() -> dict[str, object]:
    return {
        "schema_version": "1.0", "task_id": "s3-verify", "matter_id": "s3-matter",
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "verify", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": None, "target_scope": None, "base_artifact_ref": None,
        "resume_run_id": None, "parent_output_contract_ref": None, "document_contract_ref": None,
        "benchmark_execution_ref": None, "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def main() -> int:
    errors: list[str] = []
    for relative in RETIRED:
        if (HARNESS / relative).exists():
            errors.append(f"retired_identity_backing_present:{relative}")
    for path in SURFACES:
        text = path.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_BACKING:
            if forbidden in text:
                errors.append(f"forbidden_host_backing:{path.relative_to(ROOT)}:{forbidden}")
    entry_tree = ast.parse((HARNESS / "public_entry.py").read_text(encoding="utf-8"))
    execute = next(node for node in entry_tree.body if isinstance(node, ast.FunctionDef) and node.name == "execute_public")
    if [argument.arg for argument in execute.args.args] != ["request"]:
        errors.append("public_entry_identity_override_present")
    catalog = json.loads((ROOT / "rules/contracts/contract-catalog.json").read_text(encoding="utf-8"))
    for schema in (
        "host-dispatch.schema.json",
        "host-event.schema.json", "host-evidence.schema.json", "leaf-policy.schema.json",
    ):
        if schema not in catalog["contracts"] or not (ROOT / "rules/contracts" / schema).is_file():
            errors.append(f"host_contract_missing:{schema}")
    event_contract = json.loads((ROOT / "rules/contracts/host-event.schema.json").read_text(encoding="utf-8"))
    for field in ("dispatch_id", "ticket_hash", "sequence", "observed_at"):
        if field not in event_contract.get("required", []):
            errors.append(f"host_event_binding_field_missing:{field}")
    if "broker_signature" in event_contract.get("required", []) or "broker_signature" in event_contract.get("properties", {}):
        errors.append("host_event_broker_signature_still_present")

    import legal_harness_adapters.workbuddy_v1 as _adapter_module

    for attribute in ("WorkBuddyHostAdapter", "child_session_of", "terminal_state_of", "verify_raw_events"):
        if not callable(getattr(_adapter_module, attribute, None)):
            errors.append(f"adapter_behavior_surface_missing:{attribute}")

    adapter_source = (HARNESS / "host_adapter.py").read_text(encoding="utf-8") + (ROOT / "src/legal_harness_adapters/workbuddy_v1/adapter.py").read_text(encoding="utf-8")
    # SPLIT-LOCAL-3: no TTL / tree hash / signature machinery may return.
    for retired_marker in (
        "HOST_PROBE_MAX_TTL", "hash_installer_v1_tree", "hash_plugin_tree",
        "load_protected_key", "broker_signature", "HOST_PROBE_RECEIPT_FIELDS",
    ):
        if retired_marker in adapter_source:
            errors.append(f"retired_probe_machinery_present:{retired_marker}")
    # Binding-based structural verification must remain.
    for marker in (
        "host_probe_receipt_missing", "host_probe_receipt_corrupt",
        "host_event_ticket_mismatch", "host_event_outside_dispatch_window",
        "host_event_time_not_monotonic", "host_event_fields_not_closed",
    ):
        if marker not in adapter_source:
            errors.append(f"host_evidence_binding_gate_missing:{marker}")

    from legal_harness.contracts.generated_contracts import PUBLIC_REQUEST_FIELDS as _public_fields

    for field in (
        "base_artifact_ref", "parent_output_contract_ref",
        "document_contract_ref", "benchmark_execution_ref",
    ):
        if field not in _public_fields:
            errors.append(f"direct_business_ref_gate_missing:{field}")
    if "direct_business_refs" not in (ROOT / "src/legal_harness/state/matter_store.py").read_text(encoding="utf-8"):
        errors.append("direct_business_ref_gate_missing:direct_business_refs")
    agents = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8")).get("agents")
    if agents != ["case-conductor", "intake-evidence-agent", "legal-research-agent", "drafting-agent", "adversarial-review-agent"]:
        errors.append(f"exact_agent_set_drift:{agents}")

    with tempfile.TemporaryDirectory(prefix="lh-s3-verify-") as temporary:
        # 1. Missing host receipt reports CLOSED_BLOCK honestly — informational only.
        adapter = WorkBuddyHostAdapter(Path(temporary), plugin_root=ROOT)
        probe = adapter.probe()
        if probe.ready or probe.status != "CLOSED_BLOCK" or "host_probe_receipt_missing" not in probe.reasons:
            errors.append(f"missing_host_receipt_not_closed_block:{probe.as_dict()}")
        # 2. The run starts and proceeds in main-session mode; nothing is blocked.
        service = ApplicationService(Path(temporary))
        proposal = service.start(request())
        if (
            proposal.get("status") != "NEEDS_TASK_DECISION"
            or proposal.get("reason") != "initial_task_plan_confirmation_required"
            or "start_receipt" in proposal
        ):
            errors.append("initial_task_plan_gate_not_closed")
        else:
            receipt = service.decide_task_plan(confirm_initial(proposal["task_plan"]))
            if receipt.get("status") != "ACCEPTED" or "start_receipt" not in receipt:
                errors.append(f"task_plan_decision_not_accepted:{receipt.get('status')}:{receipt.get('reason')}")
            else:
                if receipt.get("execution_mode") != "main_session":
                    errors.append(f"run_start_execution_mode_not_honest:{receipt.get('execution_mode')}")
                host_probe = receipt.get("host_probe")
                # Either no probe at all or an honestly recorded CLOSED_BLOCK probe;
                # both are informational and must not block the start.
                if host_probe is not None and not (
                    isinstance(host_probe, dict)
                    and host_probe.get("status") == "CLOSED_BLOCK"
                    and any("host_probe_receipt_missing" in str(reason) for reason in host_probe.get("reasons", []))
                ):
                    errors.append(f"run_start_host_probe_not_honest:{host_probe}")
                if receipt.get("dispatch_ready") is not True:
                    errors.append("run_start_dispatch_blocked_without_host")
                states = [node["state"] for node in receipt["start_receipt"]["nodes"]]
                if not states or set(states) != {"PENDING"}:
                    errors.append(f"run_start_nodes_not_pending:{states}")
                # 3. next_dispatch works in main-session mode (no host licence needed).
                dispatch = service.next_dispatch(str(receipt["start_receipt"]["run_id"]))
                if dispatch.get("status") != "ACCEPTED" or dispatch.get("execution_mode") != "main_session":
                    errors.append(f"next_dispatch_blocked_without_host:{dispatch.get('status')}:{dispatch.get('reason')}")
        # 4. A READY receipt without reasons marks the host ready — still informational.
        ready_root = Path(temporary) / "ready"
        (ready_root / "host").mkdir(parents=True)
        (ready_root / "host" / "host-probe-receipt.json").write_text(json.dumps({
            "schema_version": "1.0", "status": "READY", "build": "s3-verifier",
            "reasons": [], "observed_at": datetime.now(UTC).isoformat(),
        }), encoding="utf-8")
        ready_probe = WorkBuddyHostAdapter(ready_root, plugin_root=ROOT).probe()
        if not ready_probe.ready:
            errors.append(f"ready_host_receipt_not_ready:{ready_probe.as_dict()}")

    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[PASS] S3 exact five-agent host boundary; probe informational, binding-based event verification intact")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
