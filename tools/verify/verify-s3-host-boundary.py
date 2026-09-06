#!/usr/bin/env python3
"""Verify S3 exact-agent host boundary and current honest closed block."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tools/workflow-tools/harness"
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.application_service import ApplicationService  # noqa: E402
from harness.host_adapter import WorkBuddyHostAdapter  # noqa: E402


RETIRED = ("agent_result.py", "execution.py", "preflight.py", "trace_importer.py")
FORBIDDEN_BACKING = ("CLAUDE_SESSION_ID", "harness_dispatch_token", "explicit_host_session", "general-purpose")
SURFACES = (
    HARNESS / "public_entry.py", HARNESS / "application_service.py", HARNESS / "host_adapter.py",
    HARNESS / "matter_store.py", ROOT / "commands/legal-harness.md",
    ROOT / "skills/legal-harness/ENTRY_CONTRACT.md",
)
TASK_PLAN_KEY = b"s3-verifier-task-plan-key-at-least-32-bytes"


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
    return unsigned | {"decision_signature": hmac.new(TASK_PLAN_KEY, canonical, hashlib.sha256).hexdigest()}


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
        "host-probe-receipt.schema.json", "host-dispatch.schema.json",
        "host-event.schema.json", "host-evidence.schema.json", "leaf-policy.schema.json",
    ):
        if schema not in catalog["contracts"] or not (ROOT / "rules/contracts" / schema).is_file():
            errors.append(f"host_contract_missing:{schema}")
    probe_contract = catalog["contracts"].get("host-probe-receipt.schema.json", {})
    for field in (
        "plugin_root_hash", "release_envelope_hash", "installed_tree_sha256",
        "observed_at", "expires_at", "host_signature",
    ):
        if field not in probe_contract.get("required", []):
            errors.append(f"host_probe_contract_field_missing:{field}")
    adapter_source = (HARNESS / "host_adapter.py").read_text(encoding="utf-8") + (ROOT / "src/legal_harness_adapters/workbuddy_v1/adapter.py").read_text(encoding="utf-8")
    for marker in (
        "HOST_PROBE_MAX_TTL", "host_probe_receipt_from_future",
        "host_executable_hash_drift", "host_plugin_root_hash_drift",
        "host_installed_tree_hash_drift", "hash_installer_v1_tree",
        "host_event_time_not_monotonic",
        "host_event_outside_dispatch_window",
    ):
        if marker not in adapter_source:
            errors.append(f"host_freshness_or_evidence_gate_missing:{marker}")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "src"))
    from legal_harness.contracts.generated_contracts import PUBLIC_REQUEST_FIELDS as _public_fields

    for field in (
        "base_artifact_ref", "parent_output_contract_ref",
        "document_contract_ref", "benchmark_execution_ref",
    ):
        if field not in _public_fields:
            errors.append(f"direct_business_ref_gate_missing:{field}")
    if "direct_business_refs" not in (ROOT / "src/legal_harness/state/matter_store.py").read_text(encoding="utf-8"):
        errors.append("direct_business_ref_gate_missing:direct_business_refs")
    if "except HostAdapterUnavailable" not in (HARNESS / "public_entry.py").read_text(encoding="utf-8"):
        errors.append("public_entry_host_unavailability_not_closed")
    agents = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8")).get("agents")
    if agents != ["case-conductor", "intake-evidence-agent", "legal-research-agent", "drafting-agent", "adversarial-review-agent"]:
        errors.append(f"exact_agent_set_drift:{agents}")
    probe = WorkBuddyHostAdapter().probe()
    if probe.ready or probe.status != "CLOSED_BLOCK":
        errors.append("current_unqualified_host_not_closed")
    with tempfile.TemporaryDirectory(prefix="lh-s3-verify-") as temporary:
        service = ApplicationService(Path(temporary))
        proposal = service.start(request())
        if (
            proposal.get("status") != "NEEDS_TASK_DECISION"
            or proposal.get("reason") != "initial_task_plan_confirmation_required"
            or "start_receipt" in proposal
        ):
            errors.append("initial_task_plan_gate_not_closed")
            receipt = {}
        else:
            credentials = service.store.state_root / "credentials"
            credentials.mkdir(parents=True, exist_ok=True)
            (credentials / "task-plan-decision-verification.key").write_bytes(TASK_PLAN_KEY)
            receipt = service.decide_task_plan(confirm_initial(proposal["task_plan"]))
        if receipt.get("reason") != "no_qualified_workbuddy_host" or receipt.get("production_ready") is not False:
            errors.append("public_host_block_not_honest")
        states = [
            node["state"]
            for node in service.store.nodes(receipt["start_receipt"]["run_id"])
        ] if "start_receipt" in receipt else []
        if not states or set(states) != {"PENDING"}:
            errors.append(f"unqualified_host_created_dispatch:{states}")
    if errors:
        for error in errors:
            print(f"[FAIL] {error}")
        return 1
    print("[PASS] S3 exact five-agent host boundary; current WorkBuddy remains CLOSED_BLOCK")
    return 0


    import sys as _sys
    _sys.path.insert(0, str(ROOT / "src"))
    import legal_harness_adapters.workbuddy_v1 as _adapter_module

    for attribute in ("WorkBuddyHostAdapter", "child_session_of", "terminal_state_of", "verify_raw_events"):
        if not callable(getattr(_adapter_module, attribute, None)):
            errors.append(f"adapter_behavior_surface_missing:{attribute}")

if __name__ == "__main__":
    raise SystemExit(main())
