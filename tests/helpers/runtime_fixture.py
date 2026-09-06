"""Test-only builder for the signed user-plan and WorkBuddy host evidence chain."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))

from harness.host_adapter import (  # noqa: E402
    HostDispatchBroker,
    HostEventImporter,
    WorkBuddyHostAdapter,
    hash_installer_v1_tree,
    hash_plugin_tree,
)
from harness.matter_store import MatterStore  # noqa: E402


TASK_PLAN_KEY = b"task-plan-test-verification-key-32-bytes"
BROKER_KEY = b"broker-test-verification-key-32-bytes!!"
CORE_KEY = b"core-test-sealing-key-at-least-32-bytes"
VISUAL_KEY = b"visual-test-verification-key-32-bytes!"
HUMAN_DECISION_KEY = b"human-decision-test-key-at-least-32-bytes"
FINALIZATION_ASSET_KEY = b"finalization-assets-test-key-at-least-32-bytes"
QC_RECEIPT_KEY = b"qc-receipt-test-key-at-least-32-bytes"
ACTIVATION_RELEASE_ENVELOPE_HASH = "d" * 64


def sign_receipt(key: bytes, payload: dict[str, object]) -> str:
    """Canonical HMAC over the exactly-prepared payload (the caller blanks or
    omits the signature field per each receipt's own convention, like Core)."""
    return hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()


def baseline_request(**changes: object) -> dict[str, object]:
    """The 20-field closed public request every test starts from."""
    value: dict[str, object] = {
        "schema_version": "1.0", "task_id": "task-1", "matter_id": "matter-1",
        "task_type": "legal", "work_mode": "FULL_CASE", "output_type": "fact_inventory",
        "interaction_mode": "GUIDED", "objective": "test", "matter_profile_ref": "cas://matter",
        "materials_manifest_ref": "cas://materials", "target_scope": None,
        "base_artifact_ref": None, "resume_run_id": None, "parent_output_contract_ref": None,
        "document_contract_ref": None, "benchmark_execution_ref": None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }
    value.update(changes)
    return value


def canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def object_hash(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


class RuntimeFixture:
    """Exercise production gates with test-owned keys, receipts, events and CAS transcripts."""

    def __init__(self, store: MatterStore, *, now: datetime | None = None) -> None:
        self.store = store
        self.now = now or datetime.now(UTC)
        self._session_counter = 0
        self._write_credentials()
        self._write_host_probe_receipt()
        self.adapter = WorkBuddyHostAdapter(
            store.state_root,
            verification_key=BROKER_KEY,
            executable_path=self.executable_path,
            plugin_root=self.plugin_root,
            clock=lambda: self.now + timedelta(minutes=1),
        )
        self.broker = HostDispatchBroker(store, self.adapter, clock=lambda: self.now)
        # Test composition declares provenance for its own synthetic CAS
        # artifacts: any still-UNKNOWN ref crossing the egress gate from this
        # fixture is test-owned and marked DERIVED_AGENT_OUTPUT. Existing
        # (recorded) classifications such as UNSANITIZED_LOCAL_ONLY are never
        # overridden — raw materials stay dispatch-ineligible.
        original_prepare = self.broker.prepare

        def prepare_with_provenance(run_id, node_id, *, input_refs):
            for reference in input_refs or []:
                if isinstance(reference, str) and reference.startswith("cas://")                         and store.provenance_of(reference) == "UNKNOWN":
                    store.record_provenance(reference[6:], "DERIVED_AGENT_OUTPUT")
            return original_prepare(run_id, node_id, input_refs=input_refs)

        self.broker.prepare = prepare_with_provenance
        self.importer = HostEventImporter(
            store,
            broker_verification_key=BROKER_KEY,
            core_seal_key=CORE_KEY,
            clock=lambda: self.now + timedelta(minutes=1),
        )

    def _write_credentials(self) -> None:
        credentials = self.store.state_root / "credentials"
        credentials.mkdir(parents=True, exist_ok=True)
        (credentials / "task-plan-decision-verification.key").write_bytes(TASK_PLAN_KEY)
        (credentials / "visual-receipt-verification.key").write_bytes(VISUAL_KEY)
        (credentials / "human-decision-verification.key").write_bytes(HUMAN_DECISION_KEY)
        (credentials / "finalization-assets-verification.key").write_bytes(FINALIZATION_ASSET_KEY)
        (credentials / "qc-receipt-verification.key").write_bytes(QC_RECEIPT_KEY)
        (credentials / "host-broker-verification.key").write_bytes(BROKER_KEY)

    def _write_host_probe_receipt(self) -> None:
        self.executable_path = self.store.state_root / "host/fixture-workbuddy.exe"
        self.executable_path.parent.mkdir(parents=True, exist_ok=True)
        self.executable_path.write_bytes(b"fixture-workbuddy-executable")
        self.plugin_root = self.store.state_root / "host/fixture-plugin-root"
        self.plugin_root.mkdir(parents=True, exist_ok=True)
        (self.plugin_root / "plugin.json").write_text('{"name":"fixture"}\n', encoding="utf-8")
        probe_path = self.store.state_root / "host/host-probe-receipt.json"
        probe_path.parent.mkdir(parents=True, exist_ok=True)
        receipt: dict[str, Any] = {
            "schema_version": "1.0",
            "receipt_id": "fixture-host-probe",
            "status": "READY",
            "build": "fixture-qualified-build",
            "executable_hash": hashlib.sha256(self.executable_path.read_bytes()).hexdigest(),
            "plugin_root_hash": hash_plugin_tree(self.plugin_root),
            "release_envelope_hash": ACTIVATION_RELEASE_ENVELOPE_HASH,
            "installed_tree_sha256": hash_installer_v1_tree(self.plugin_root),
            "qualified_for_production": True,
            "registry_qualified": True,
            "hooks_complete": True,
            "hooks_fail_closed": True,
            "restricted_leaf": True,
            "exact_agent_runtime": True,
            "reasons": [],
            "observed_at": self.now.isoformat(),
            "expires_at": (self.now + timedelta(minutes=4)).isoformat(),
        }
        receipt["host_signature"] = hmac.new(BROKER_KEY, canonical(receipt), hashlib.sha256).hexdigest()
        probe_path.write_text(json.dumps(receipt, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def start(self, request: dict[str, Any]) -> dict[str, Any]:
        plan = self.store.propose_initial_task_plan(request)
        if plan["status"] == "proposed_task":
            decision = self.confirm_initial_decision(plan)
            outcome = self.store.decide_task_plan(decision)
            if outcome["status"] != "APPROVED":
                raise AssertionError(f"initial plan was not approved: {outcome}")
        elif plan["status"] not in {"approved", "consumed"}:
            raise AssertionError(f"initial plan cannot start a run: {plan}")
        return self.store.start_run(request, approved_plan_id=str(plan["plan_id"]))

    def confirm_initial_decision(self, plan: dict[str, Any]) -> dict[str, Any]:
        return self.task_plan_decision(plan, "CONFIRM_INITIAL")

    def document_contract_ref(
        self, document_type: str = "complaint", *, template_id: str | None = "complaint-v1",
    ) -> str:
        contract = {
            "schema_version": "1.0", "document_type": document_type,
            "content_contract_ref": None, "expression_profile_key": None,
            "template_id": template_id, "slot_schema_ref": None,
            "terminal_owner": "drafting-agent", "qc_rule_ids": [],
        }
        return f"cas://{self.store.cas.put_bytes(canonical(contract))['sha256']}"

    def output_contract_ref(self, output_type: str, document_contract_ref: str | None) -> str:
        owner = {
            "fact_inventory": "intake-evidence-agent",
            "legal_research": "legal-research-agent",
            "material_analysis": "intake-evidence-agent",
            "formal_document": "drafting-agent",
            "decision_brief": "case-conductor",
        }[output_type]
        contract = {
            "schema_version": "1.0", "output_type": output_type, "terminal_owner": owner,
            "document_contract_ref": document_contract_ref, "tool_whitelist_id": None,
        }
        return f"cas://{self.store.cas.put_bytes(canonical(contract))['sha256']}"

    def task_plan_decision(
        self,
        plan: dict[str, Any],
        decision: str,
        *,
        revised_tasks: list[str] | None = None,
        receipt_id: str | None = None,
        nonce: str | None = None,
    ) -> dict[str, Any]:
        decided_at = datetime.now(UTC)
        unsigned: dict[str, Any] = {
            "schema_version": "1.0",
            "receipt_id": receipt_id or "decision-" + secrets.token_hex(16),
            "plan_id": plan["plan_id"],
            "matter_id": plan["matter_id"],
            "run_id": plan["source_run_id"],
            "plan_revision": plan["plan_revision"],
            "graph_revision": plan["graph_revision"],
            "proposed_tasks_hash": plan["proposed_tasks_hash"],
            "decision": decision,
            "revised_tasks": revised_tasks or [],
            "user_message_hash": hashlib.sha256(f"fixture user decision:{decision}".encode("utf-8")).hexdigest(),
            "user_subject": "fixture-user",
            "nonce": nonce or secrets.token_urlsafe(24),
            "decided_at": decided_at.isoformat(),
            "expires_at": (decided_at + timedelta(minutes=10)).isoformat(),
        }
        return unsigned | {
            "decision_signature": hmac.new(TASK_PLAN_KEY, canonical(unsigned), hashlib.sha256).hexdigest()
        }

    def human_decision_receipt(
        self,
        matter_id: str,
        run_id: str,
        defect_id: str,
        *,
        receipt_id: str | None = None,
        nonce: str | None = None,
        issued_at: datetime | None = None,
        expires_at: datetime | None = None,
        changes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        issued = issued_at or datetime.now(UTC)
        unsigned: dict[str, Any] = {
            "schema_version": "1.0",
            "receipt_id": receipt_id or "human-decision-" + secrets.token_hex(12),
            "decision_kind": "DEFECT_GAP_ACCEPTANCE",
            "matter_id": matter_id,
            "run_id": run_id,
            "defect_id": defect_id,
            "decision": "ACCEPTED_GAP",
            "user_message_hash": hashlib.sha256(b"fixture user accepted note gap").hexdigest(),
            "nonce": nonce or secrets.token_urlsafe(24),
            "issued_at": issued.isoformat(),
            "expires_at": (expires_at or issued + timedelta(minutes=10)).isoformat(),
            "single_use": True,
        }
        unsigned.update(changes or {})
        return unsigned | {
            "host_signature": hmac.new(HUMAN_DECISION_KEY, canonical(unsigned), hashlib.sha256).hexdigest()
        }

    def ready_nodes(self, run_id: str) -> list[dict[str, Any]]:
        run = self.store.run(run_id)
        nodes = self.store.nodes(run_id)
        states = {str(node["node_id"]): str(node["state"]) for node in nodes}
        accepted_states = {"RESULT_ACCEPTED"}
        if run["phase"] == "FINALIZATION" and run["output_type"] != "formal_document":
            accepted_states.add("CANCELLED")
        return [
            node
            for node in nodes
            if node["state"] == "PENDING"
            and all(states.get(dependency) in accepted_states for dependency in json.loads(node["depends_on_json"]))
        ]

    def one_ready_node(self, run_id: str) -> dict[str, Any]:
        ready = self.ready_nodes(run_id)
        if len(ready) != 1:
            raise AssertionError(f"expected one ready node, got {ready}")
        return ready[0]

    def signed_event(
        self,
        dispatch: dict[str, Any],
        sequence: int,
        event_type: str,
        outcome: str,
        *,
        child_session_id: str | None,
        result_hash: str | None = None,
        transcript_hash: str | None = None,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        role = role_id or dispatch["ticket"]["role_id"]
        opened_at = datetime.fromisoformat(
            self.store.host_dispatch(str(dispatch["dispatch_id"]))["created_at"],
        )
        base_time = max(self.now, opened_at)
        unsigned: dict[str, Any] = {
            "schema_version": "1.0",
            "event_id": f"event-{dispatch['dispatch_id']}-{sequence}",
            "dispatch_id": dispatch["dispatch_id"],
            "sequence": sequence,
            "event_type": event_type,
            "outcome": outcome,
            "role_id": role,
            "agent_type": role,
            "child_session_id": child_session_id,
            "ticket_hash": dispatch["ticket_hash"],
            "result_hash": result_hash,
            "transcript_hash": transcript_hash,
            "observed_at": (base_time + timedelta(seconds=sequence)).isoformat(),
        }
        return unsigned | {
            "broker_signature": hmac.new(BROKER_KEY, canonical(unsigned), hashlib.sha256).hexdigest()
        }

    def success_bundle(
        self,
        dispatch: dict[str, Any],
        node_result: dict[str, Any],
        *,
        child_session_id: str | None = None,
    ) -> dict[str, Any]:
        session = child_session_id or self._next_session_id(dispatch)
        transcript_hash = str(
            self.store.cas.put_bytes(f"fixture transcript:{session}".encode("utf-8"))["sha256"]
        )
        result_hash = object_hash(node_result)
        events = [
            self.signed_event(dispatch, 0, "PreToolUse", "PASS", child_session_id=None),
            self.signed_event(dispatch, 1, "SubagentStart", "PASS", child_session_id=session),
            self.signed_event(dispatch, 2, "SubagentStop", "PASS", child_session_id=session),
            self.signed_event(
                dispatch,
                3,
                "PostToolUse",
                "PASS",
                child_session_id=session,
                result_hash=result_hash,
                transcript_hash=transcript_hash,
            ),
        ]
        return {
            "schema_version": "1.0",
            "dispatch_id": dispatch["dispatch_id"],
            "capability_lease": dispatch["capability_lease"],
            "events": events,
        }

    def accept_result(
        self,
        run_id: str,
        node_result: dict[str, Any],
        *,
        input_refs: list[str] | None = None,
        fault_injector: Callable[[str], None] | None = None,
        child_session_id: str | None = None,
    ) -> dict[str, Any]:
        self.bind_required_outputs(run_id, node_result)
        dispatch = self.broker.prepare(
            run_id,
            str(node_result["node_id"]),
            input_refs=input_refs or [],
        )
        bundle = self.success_bundle(dispatch, node_result, child_session_id=child_session_id)
        if fault_injector is None:
            return self.importer.accept(bundle, node_result)
        original_apply = self.store.apply_node_result_to_matter

        def apply_with_fault(
            target_run_id: str,
            target_result: dict[str, Any],
            *,
            host_evidence_id: str,
            **_: object,
        ) -> dict[str, Any]:
            return original_apply(
                target_run_id,
                target_result,
                host_evidence_id=host_evidence_id,
                fault_injector=fault_injector,
            )

        self.store.apply_node_result_to_matter = apply_with_fault  # type: ignore[method-assign]
        try:
            return self.importer.accept(bundle, node_result)
        finally:
            self.store.apply_node_result_to_matter = original_apply  # type: ignore[method-assign]

    def bind_required_outputs(self, run_id: str, node_result: dict[str, Any]) -> dict[str, Any]:
        """Attach real CAS outputs to concise test results before the signed result hash is built."""

        if "outputs" in node_result:
            return node_result
        node = next(
            row for row in self.store.nodes(run_id)
            if row["node_id"] == node_result["node_id"]
        )
        required = json.loads(node["required_outputs_json"])
        artifacts = node_result.get("artifacts")
        if not isinstance(artifacts, list):
            raise AssertionError("fixture result artifacts must be a list")
        output_hashes = []
        run = self.store.run(run_id)
        for index, kind in enumerate(required):
            if kind == "decision_strategy" and run["output_type"] == "decision_brief":
                decision_basis = {
                    "schema_version": "1.0", "matter_id": run["matter_id"], "run_id": run_id,
                    "key_questions": ["本案下一步应采取什么行动？"],
                    "decisions": ["按现有证据与法源确定下一步方案"],
                    "actions": ["执行决策简报所列行动"], "major_risks": [],
                    "user_decisions": [], "blockers": [], "responsibility_scope": "仅限本次委托范围",
                    "passed_checks": [], "evidence_details": [], "open_gaps": [],
                }
                output_hashes.append(str(self.store.cas.put_bytes(canonical(decision_basis))["sha256"]))
            elif artifacts:
                output_hashes.append(str(artifacts[min(index, len(artifacts) - 1)]))
            else:
                output_hashes.append(str(self.store.cas.put_bytes(
                    f"fixture output:{run_id}:{node_result['node_id']}:{kind}".encode("utf-8"),
                )["sha256"]))
        node_result["outputs"] = [
            {"output_kind": kind, "artifact_sha256": sha256}
            for kind, sha256 in zip(required, output_hashes, strict=True)
        ]
        return node_result

    def complete_graph(
        self,
        run_id: str,
        result_factory: Callable[[dict[str, Any], bool], dict[str, Any]],
    ) -> None:
        first = True
        while True:
            ready = self.ready_nodes(run_id)
            if not ready:
                return
            for node in ready:
                self.accept_result(run_id, result_factory(node, first))
                first = False

    def _next_session_id(self, dispatch: dict[str, Any]) -> str:
        self._session_counter += 1
        return f"fixture-session-{self._session_counter}-{dispatch['dispatch_id']}"
