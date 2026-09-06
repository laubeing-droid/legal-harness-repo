"""Core application boundary over the single state authority (LHRP-1).

Host-specific composition (WorkBuddy probe, broker, importer) is injected via
probe_provider / event_importer_factory by the Target or legacy composition;
the Core never imports host or adapter modules.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from ..contracts.contract_validation import validate_target_public_request
from ..finalization import FinalizationService
from ..governance.activation_controller import (
    ActivationError,
    IncidentController,
    IncidentDegradedError,
    gate_ids,
    verify_activation_state,
)
from ..governance.keys import read_protected_key
from ..state.matter_store import MatterStore
from ..manuals import ManualService
from ..orchestration.manual_bundle import ManualBundle
from ..providers import HolidayCalendarPort, KnowledgeProviderPort, ProviderHub, load_cas_json
from ..qc import DefectRegistry, QCService
from ..runtime.protocol import canonical_json
from ..workbuddy_yaml import safe_load_path


ROOT = Path(__file__).resolve().parents[3]
PRODUCTION_GATES_PATH = ROOT / "rules/production-gates.yaml"
ACTIVATION_LEDGER_PATH = Path("activation/activation-ledger.json")


class ApplicationService:
    def __init__(
        self, state_root: Path, *,
        material_root: Path | None = None,
        knowledge_provider: KnowledgeProviderPort | None = None,
        holiday_calendar: HolidayCalendarPort | None = None,
        runtime_adapter: Any | None = None,
        broker_verification_key: bytes | None = None,
        probe_provider: Callable[[], Any] | None = None,
        event_importer_factory: Callable[[], Any] | None = None,
        dispatch_broker: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.store = MatterStore(state_root)
        # Runtime Adapter Port injection point (LHRP-1).
        self.runtime_adapter = runtime_adapter
        self._broker_verification_key = broker_verification_key
        self._probe_provider = probe_provider
        self._event_importer_factory = event_importer_factory
        self._dispatch_broker = dispatch_broker
        # request-scoped HostProbe cache: one probe per ApplicationService call
        # window (60s <= probe TTL); dispatch (require_ready) always re-probes.
        self._probe_cache: tuple[Any, float] | None = None
        self.providers = ProviderHub(
            self.store, material_root=material_root, knowledge_provider=knowledge_provider,
            holiday_calendar=holiday_calendar,
        )
        self.manuals = ManualService(state_root)
        self.defects = DefectRegistry(self.store)
        self.qc = QCService(self.store)
        self.finalization = FinalizationService(self.store)

    def _probe(self, *, use_cache: bool = True) -> Any:
        """Runtime-neutral probe; provider injected by composition."""
        import time

        if use_cache and self._probe_cache is not None:
            probe, cached_at = self._probe_cache
            if time.monotonic() - cached_at < 60.0:
                return probe
        if self._probe_provider is not None:
            probe = self._probe_provider()
        elif self.runtime_adapter is not None:
            probe = self.runtime_adapter.probe()
        else:
            raise RuntimeError("runtime_adapter_not_composed")
        self._probe_cache = (probe, time.monotonic())
        return probe

    def _resolve_broker_key(self) -> bytes | None:
        return self._broker_verification_key

    def start(self, request: dict[str, Any]) -> dict[str, Any]:
        try:
            validate_target_public_request(request)
        except (ValueError, TypeError) as error:
            self.store.record_activity(
                "request_rejected",
                {"reason": str(error), "task_id": str(request.get("task_id", "")) if isinstance(request, dict) else ""},
            )
            raise
        if request["task_type"] == "tool":
            provider_result = self.providers.execute(
                task_id=request["task_id"], matter_id=request["matter_id"],
                operation=request["tool_operation"],
                input_value=load_cas_json(self.store, request["tool_input_ref"]),
            )
            return {"schema_version": "1.0", "entrypoint": "legal-harness"} | provider_result
        self._verify_material_manifest_ref(request["materials_manifest_ref"], request["matter_id"])
        self.store.validate_request_business_refs(request)
        blocked = self._incident_new_task_gate(request, "start")
        if blocked is not None:
            return blocked
        self.store.create_matter(str(request["matter_id"]), str(request["matter_profile_ref"]))
        plan = self.store.propose_initial_task_plan(request)
        if plan["status"] == "proposed_task":
            return self._task_decision_response(plan, reason="initial_task_plan_confirmation_required")
        if plan["status"] == "rejected":
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "CLOSED_BLOCK", "reason": "task_plan_rejected",
                "production_ready": False, "formal_legal_conclusion": False,
                "task_plan": plan,
            }
        blocked = self._incident_new_task_gate(request, "start_run")
        if blocked is not None:
            return blocked | {"task_plan": plan}
        run = self.store.start_run(request, approved_plan_id=plan["plan_id"])
        return self._run_start_response(run)

    def decide_task_plan(self, decision: dict[str, Any]) -> dict[str, Any]:
        if isinstance(decision, dict) and decision.get("decision") == "ACCEPT":
            run_id = decision.get("run_id")
            if isinstance(run_id, str) and run_id:
                self.store._verify_task_plan_decision(decision)
                plan = self.store.task_plan(str(decision.get("plan_id", "")))
                bindings = (
                    decision.get("matter_id"), run_id, decision.get("plan_revision"),
                    decision.get("graph_revision"), decision.get("proposed_tasks_hash"),
                )
                expected = (
                    plan["matter_id"], plan["source_run_id"], plan["plan_revision"],
                    plan["graph_revision"], plan["proposed_tasks_hash"],
                )
                if (
                    plan["plan_kind"] == "expansion"
                    and plan["status"] == "proposed_task"
                    and bindings == expected
                ):
                    blocked = self._incident_new_task_gate(
                        self.store.run(run_id), "accept_expansion_task_plan",
                    )
                    if blocked is not None:
                        return blocked | {
                            "decision_status": "PENDING", "task_plan": plan,
                        }
        outcome = self.store.decide_task_plan(decision)
        plan = outcome["task_plan"]
        if outcome["replayed"]:
            if outcome["status"] == "NEEDS_TASK_DECISION":
                response = self._task_decision_response(
                    plan, reason="revised_task_plan_confirmation_required",
                )
                response["decision_replayed"] = True
                return response
            if outcome["status"] == "REJECTED":
                return {
                    "schema_version": "1.0", "entrypoint": "legal-harness",
                    "status": "CLOSED_BLOCK", "reason": "task_plan_rejected",
                    "production_ready": False, "formal_legal_conclusion": False,
                    "decision_status": "REJECTED", "task_plan": plan,
                    "decision_replayed": True,
                }
            if plan["plan_kind"] == "initial" and outcome["status"] in {"APPROVED", "CONSUMED"}:
                request = self.store.task_plan_request(plan["plan_id"])
                blocked = self._incident_new_task_gate(request, "start_run")
                if blocked is not None:
                    return blocked | {
                        "decision_status": outcome["status"], "task_plan": plan,
                        "decision_replayed": True,
                    }
                response = self._run_start_response(
                    self.store.start_run(request, approved_plan_id=plan["plan_id"]),
                )
                response["decision_replayed"] = True
                return response
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "ACCEPTED", "reason": "task_plan_decision_replayed",
                "production_ready": False, "formal_legal_conclusion": False,
                "decision_status": outcome["status"], "task_plan": plan,
            }
        if outcome["status"] == "APPROVED":
            request = self.store.task_plan_request(plan["plan_id"])
            blocked = self._incident_new_task_gate(request, "start_run")
            if blocked is not None:
                return blocked | {"decision_status": "APPROVED", "task_plan": plan}
            run = self.store.start_run(request, approved_plan_id=plan["plan_id"])
            return self._run_start_response(run)
        if outcome["status"] == "NEEDS_TASK_DECISION":
            return self._task_decision_response(plan, reason="revised_task_plan_confirmation_required")
        if outcome["status"] == "REJECTED":
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "CLOSED_BLOCK", "reason": "task_plan_rejected",
                "production_ready": False, "formal_legal_conclusion": False,
                "decision_status": outcome["status"], "task_plan": plan,
            }
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED", "reason": None,
            "production_ready": False, "formal_legal_conclusion": False,
            "decision_status": outcome["status"], "task_plan": plan,
            "run": self.store.run(str(plan["source_run_id"])),
        }

    def _run_start_response(self, run: dict[str, Any]) -> dict[str, Any]:
        nodes = self.store.nodes(run["run_id"])
        roles = list(dict.fromkeys(node["role_id"] for node in nodes))
        readiness = self._run_execution_readiness(run)
        dispatch_ready = readiness["status"] == "PASS"
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED" if dispatch_ready else "CLOSED_BLOCK",
            "reason": readiness["reason"],
            "dispatch_ready": dispatch_ready,
            "production_ready": readiness["production_ready"],
            "formal_legal_conclusion": False,
            "start_receipt": {
                "run_id": run["run_id"], "matter_id": run["matter_id"], "task_id": run["task_id"],
                "work_mode": run["work_mode"], "output_type": run["output_type"],
                "interaction_mode": run["interaction_mode"], "graph_hash": run["graph_hash"],
                "owner_agent": roles[0] if roles else None, "team": roles,
                "nodes": [
                    {
                        "node_id": node["node_id"], "node_type": node["node_type"],
                        "capability": node["capability"], "role_id": node["role_id"],
                        "role_contract_hash": node["role_contract_hash"], "state": node["state"],
                    }
                    for node in nodes
                ],
            },
            "host_probe": readiness["host_probe"],
            "manual_readiness": readiness["manual_readiness"],
            "finalization_readiness": readiness["finalization_readiness"],
            "production_readiness": readiness["production_readiness"],
            "execution_readiness": readiness,
            "open_gaps": readiness["blockers"],
        }

    def _run_execution_readiness(self, run: dict[str, Any]) -> dict[str, Any]:
        probe = self._probe()
        manual_readiness = self._core_readiness(run)
        runtime_readiness = self._runtime_readiness(probe)
        deployment_readiness = self._deployment_readiness(run, probe)
        activation_required = run["interaction_mode"] != "BENCHMARK"
        blockers = list(dict.fromkeys([
            *runtime_readiness["blockers"],
            *manual_readiness["blockers"],
            *([] if not activation_required else deployment_readiness["blockers"]),
        ]))
        return {
            "status": "PASS" if not blockers else "CLOSED_BLOCK",
            "reason": blockers[0] if blockers else None,
            "run_id": run.get("run_id"), "interaction_mode": run["interaction_mode"],
            "activation_required": activation_required,
            "production_ready": not blockers and deployment_readiness["detail"]["status"] == "PASS",
            "host_probe": probe.as_dict(), "manual_readiness": manual_readiness["detail"]["manual_readiness"],
            "finalization_readiness": manual_readiness["detail"]["finalization_readiness"],
            "production_readiness": deployment_readiness["detail"], "blockers": blockers,
        }

    def _core_readiness(self, run: dict[str, Any]) -> dict[str, Any]:
        manual_readiness = self.manuals.readiness()
        finalization_readiness = self.finalization.readiness()
        blockers = [
            *([] if manual_readiness["status"] == "PASS" else [manual_readiness["reason"]]),
            *([] if run["output_type"] != "formal_document" or finalization_readiness["status"] == "PASS" else [finalization_readiness["reason"]]),
        ]
        return {
            "status": "PASS" if not blockers else "CLOSED_BLOCK",
            "blockers": blockers,
            "detail": {
                "manual_readiness": manual_readiness,
                "finalization_readiness": finalization_readiness,
            },
        }

    def _runtime_readiness(self, probe: Any) -> dict[str, Any]:
        return {
            "status": "PASS" if probe.ready else "CLOSED_BLOCK",
            "blockers": [] if probe.ready else ["no_qualified_workbuddy_host"],
        }

    def _deployment_readiness(self, run: dict[str, Any], probe: Any) -> dict[str, Any]:
        production_readiness = self._production_readiness(probe)
        activation_required = run["interaction_mode"] != "BENCHMARK"
        blockers = (
            [] if not activation_required or production_readiness["status"] == "PASS"
            else [production_readiness["reason"]]
        )
        return {
            "status": "PASS" if not blockers else "CLOSED_BLOCK",
            "blockers": blockers,
            "activation_required": activation_required,
            "detail": production_readiness,
        }

    def _incident_new_task_gate(
        self, subject: dict[str, Any], operation: str,
        *, readiness: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if subject["interaction_mode"] == "BENCHMARK":
            return None
        readiness = readiness if readiness is not None else self._run_execution_readiness(subject)
        production = readiness["production_readiness"]
        if production.get("reason") != "production_incident_degraded":
            return None
        run_id = subject.get("run_id")
        self.store.record_activity(
            "run_execution_blocked",
            {"run_id": run_id, "operation": operation, "reason": "production_incident_degraded"},
        )
        response = {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "CLOSED_BLOCK", "reason": "production_incident_degraded",
            "operation": operation, "required_action": "HUMAN_TAKEOVER",
            "production_ready": False, "formal_legal_conclusion": False,
            "execution_readiness": readiness,
        }
        if run_id is not None:
            response["run_id"] = run_id
        return response

    def _execution_gate(
        self, run_id: str, operation: str, *, readiness: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        readiness = readiness if readiness is not None else self._run_execution_readiness(self.store.run(run_id))
        if readiness["status"] == "PASS":
            return None
        self.store.record_activity(
            "run_execution_blocked",
            {"run_id": run_id, "operation": operation, "reason": readiness["reason"]},
        )
        production = readiness["production_readiness"]
        required_action = (
            production.get("required_action", "HUMAN_TAKEOVER")
            if readiness["activation_required"]
            and readiness["reason"] == production.get("reason")
            else "HUMAN_INTERVENTION"
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "CLOSED_BLOCK", "reason": readiness["reason"],
            "run_id": run_id, "operation": operation,
            "required_action": required_action,
            "production_ready": False, "formal_legal_conclusion": False,
            "execution_readiness": readiness,
        }

    def production_readiness(self) -> dict[str, Any]:
        return self._production_readiness(self._probe())

    def _production_readiness(self, probe: Any) -> dict[str, Any]:
        try:
            registry = safe_load_path(PRODUCTION_GATES_PATH)
            expected_gate_ids = gate_ids(PRODUCTION_GATES_PATH)
        except (OSError, ValueError, ActivationError) as error:
            return {
                "status": "CLOSED_BLOCK", "reason": "production_gate_registry_invalid",
                "detail": str(error), "gate_count": 0,
            }
        if not isinstance(registry, dict) or set(registry) != {"schema_version", "gates"}:
            return {
                "status": "CLOSED_BLOCK", "reason": "production_gate_registry_invalid",
                "detail": "registry_fields_not_closed", "gate_count": len(expected_gate_ids),
            }
        try:
            publisher_key = read_protected_key("LH_ACTIVATION_PUBLISHER_VERIFY_KEY", self.store.state_root)
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            if not probe.ready:
                return {
                    "status": "CLOSED_BLOCK", "reason": "qualified_host_not_ready_for_activation",
                    "gate_count": len(expected_gate_ids), "activation_performed": False,
                }
            if not probe.release_envelope_hash or not probe.installed_tree_sha256:
                return {
                    "status": "CLOSED_BLOCK", "reason": "qualified_host_release_identity_missing",
                    "gate_count": len(expected_gate_ids), "activation_performed": False,
                }
            return {
                "status": "CLOSED_BLOCK", "reason": "activation_publisher_verify_key_unavailable",
                "detail": str(error), "gate_count": len(expected_gate_ids),
                "activation_performed": False,
            }
        # Single ledger verification: incident degradation reports before the
        # host gates; any other ledger failure is held until the probe gates
        # pass, preserving the previous two-pass observable behaviour.
        ledger_error: Exception | None = None
        try:
            activation = verify_activation_state(
                self.store.state_root / ACTIVATION_LEDGER_PATH,
                publisher_key,
                expected_release_envelope_hash=probe.release_envelope_hash,
                expected_installed_tree_sha256=probe.installed_tree_sha256,
                registry_path=PRODUCTION_GATES_PATH,
            )
        except IncidentDegradedError as error:
            return {
                "status": "CLOSED_BLOCK", "reason": "production_incident_degraded",
                "detail": str(error), "gate_count": len(expected_gate_ids),
                "release_envelope_hash": probe.release_envelope_hash,
                "installed_tree_sha256": probe.installed_tree_sha256,
                "activation_performed": True, "required_action": "HUMAN_TAKEOVER",
            }
        except (OSError, ValueError, ActivationError) as error:
            activation, ledger_error = None, error
        if not probe.ready:
            return {
                "status": "CLOSED_BLOCK", "reason": "qualified_host_not_ready_for_activation",
                "gate_count": len(expected_gate_ids), "activation_performed": False,
            }
        if not probe.release_envelope_hash or not probe.installed_tree_sha256:
            return {
                "status": "CLOSED_BLOCK", "reason": "qualified_host_release_identity_missing",
                "gate_count": len(expected_gate_ids), "activation_performed": False,
            }
        if ledger_error is not None:
            return {
                "status": "CLOSED_BLOCK", "reason": "production_activation_state_invalid",
                "detail": str(ledger_error), "gate_count": len(expected_gate_ids),
                "release_envelope_hash": probe.release_envelope_hash,
                "installed_tree_sha256": probe.installed_tree_sha256,
                "activation_performed": False,
            }
        return {
            "status": "PASS", "reason": None, "gate_count": len(expected_gate_ids),
            "release_envelope_hash": probe.release_envelope_hash,
            "installed_tree_sha256": probe.installed_tree_sha256,
            "activation_performed": True, "activation": activation,
        }

    @staticmethod
    def _task_decision_response(plan: dict[str, Any], *, reason: str) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "NEEDS_TASK_DECISION", "reason": reason,
            "production_ready": False, "formal_legal_conclusion": False,
            "task_plan": plan,
            "decision_request": {
                "decision_request_id": plan["plan_id"], "matter_id": plan["matter_id"],
                "run_id": plan["source_run_id"], "proposed_tasks_hash": plan["proposed_tasks_hash"],
                "plan_revision": plan["plan_revision"], "graph_revision": plan["graph_revision"],
            },
        }

    def status(self, run_id: str) -> dict[str, Any]:
        return {
            "status": "PASS", "run": self.store.run(run_id), "nodes": self.store.nodes(run_id),
            "terminal_result": self.store.terminal_result(run_id),
        }

    def advance(self, run_id: str) -> dict[str, Any]:
        blocked = self._execution_gate(run_id, "advance_round")
        if blocked is not None:
            return blocked
        return {"status": "ACCEPTED", "run": self.store.advance_round(run_id)}

    def next_dispatch(self, run_id: str) -> dict[str, Any]:
        # One execution-readiness evaluation serves both gates; only reads
        # happen between them, so recomputing would duplicate the same call's
        # probe/ledger/manual work without adding protection.
        readiness = self._run_execution_readiness(self.store.run(run_id))
        incident_blocked = self._incident_new_task_gate(
            self.store.run(run_id), "next_dispatch", readiness=readiness,
        )
        if incident_blocked is not None:
            return incident_blocked
        pending_plan = self.store.pending_task_plan(run_id)
        if pending_plan is not None:
            return self._task_decision_response(pending_plan, reason="task_plan_confirmation_required")
        if self.store.run(run_id)["status"] == "WAITING_USER":
            return {"status": "CLOSED_BLOCK", "reason": "task_plan_state_inconsistent", "run_id": run_id}
        blocked = self._execution_gate(run_id, "next_dispatch", readiness=readiness)
        if blocked is not None:
            return blocked
        nodes = self.store.nodes(run_id)
        states = {node["node_id"]: node["state"] for node in nodes}
        phase = self.store.run(run_id)["phase"]
        allowed = {"RESULT_ACCEPTED", "CANCELLED"} if phase == "FINALIZATION" else {"RESULT_ACCEPTED"}
        ready = next((
            node for node in nodes
            if node["state"] == "PENDING"
            and all(states.get(dependency) in allowed for dependency in json.loads(node["depends_on_json"]))
        ), None)
        if ready is None:
            return {"status": "CLOSED_BLOCK", "reason": "no_ready_node", "run_id": run_id}
        if self._dispatch_broker is None:
            raise RuntimeError("dispatch_broker_not_composed")
        return {"status": "ACCEPTED"} | self._dispatch_broker(
            run_id, ready["node_id"],
            input_refs=self.store.node_input_refs(run_id, ready["node_id"]),
        )

    def evaluate_qc(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "plane", "artifact_refs"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("qc_command_fields_not_closed")
        if not isinstance(command["run_id"], str) or not command["run_id"].strip():
            raise ValueError("qc_command_run_id_invalid")
        blocked = self._execution_gate(command["run_id"], "evaluate_qc")
        if blocked is not None:
            return blocked
        return self.qc.evaluate(command["run_id"], command["plane"], command["artifact_refs"])

    def read_manual_section(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "node_id", "locator"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("manual_read_command_fields_not_closed")
        bundle = ManualBundle(self.store, command["run_id"])
        locator = command["locator"]
        existing = bundle.get_read(locator)
        if existing is None:
            result = self.manuals.read_section(locator)
            content_sha256 = str(self.store.cas.put_bytes(result["text"].encode("utf-8"))["sha256"])
            self.store.record_provenance(content_sha256, "PUBLIC_KNOWLEDGE")
            registered = bundle.register_read(
                node_id=command["node_id"], locator=locator, content_ref=f"cas://{content_sha256}",
            )
            return result | {
                "manual_bundle_hash": bundle.bundle_hash(), "manual_bundle_reused": registered["reused"],
            }
        text = self.store.cas.read_bytes(existing["content_ref"][6:]).decode("utf-8", errors="strict")
        receipt = {
            "path": locator["path"], "title": locator["title"],
            "document_sha256": locator["document_sha256"], "section_sha256": locator["section_sha256"],
            "start_byte": locator["start_byte"], "end_byte": locator["end_byte"],
        }
        return {
            "status": "PASS", "text": text, **receipt,
            "read_receipt_sha256": hashlib.sha256(canonical_json(receipt)).hexdigest(),
            "manual_bundle_hash": bundle.bundle_hash(), "manual_bundle_reused": True,
        }

    def finalize_nonformal(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "artifact_ref", "open_gaps"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("nonformal_finalization_fields_not_closed")
        blocked = self._execution_gate(command["run_id"], "finalize_nonformal")
        if blocked is not None:
            return blocked
        return self.finalization.finalize_nonformal(
            command["run_id"], command["artifact_ref"], open_gaps=command["open_gaps"],
        )

    def prepare_formal(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {
            "schema_version", "run_id", "document_type", "output_name", "fills_ref",
            "qc_receipt_refs", "forbidden_values",
        }
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("formal_preparation_fields_not_closed")
        blocked = self._execution_gate(command["run_id"], "prepare_formal")
        if blocked is not None:
            return blocked
        return self.finalization.prepare_formal(
            command["run_id"], command["document_type"], command["output_name"], command["fills_ref"],
            qc_receipt_refs=command["qc_receipt_refs"], forbidden_values=command["forbidden_values"],
        )

    def commit_formal(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "visual_receipt"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("formal_commit_fields_not_closed")
        blocked = self._execution_gate(command["run_id"], "commit_formal")
        if blocked is not None:
            return blocked
        return self.finalization.commit_formal(command["run_id"], command["visual_receipt"])

    def accept_host_result(self, bundle: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or not isinstance(bundle.get("dispatch_id"), str):
            raise ValueError("host_bundle_dispatch_id_invalid")
        dispatch = self.store.host_dispatch(bundle["dispatch_id"])
        blocked = self._execution_gate(dispatch["run_id"], "accept_host_result")
        if blocked is not None:
            return blocked | {"accepted": False, "dispatch_id": dispatch["dispatch_id"]}
        if self._event_importer_factory is None:
            raise RuntimeError("event_importer_not_composed")
        importer = self._event_importer_factory()
        accepted = importer.accept(bundle, result)
        if not accepted.get("accepted"):
            return accepted
        plan = accepted["result"].get("task_plan")
        if plan is None:
            return accepted
        response = self._task_decision_response(plan, reason="new_task_confirmation_required")
        response["accepted_host_result"] = accepted
        return response

    def record_human_decision(self, receipt: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
        } | self.store.record_human_decision(receipt)

    def record_incident(self, signal: dict[str, Any]) -> dict[str, Any]:
        try:
            incident_key = read_protected_key("LH_INCIDENT_AUTHORITY_VERIFY_KEY", self.store.state_root)
            publisher_key = read_protected_key("LH_ACTIVATION_PUBLISHER_VERIFY_KEY", self.store.state_root)
            receipt = IncidentController(incident_key, publisher_key).degrade(
                self.store.state_root / ACTIVATION_LEDGER_PATH, signal,
            )
        except HostAdapterUnavailable as error:
            raise ValueError("incident_verification_key_unavailable") from error
        except ActivationError as error:
            raise ValueError(f"incident_signal_rejected:{error}") from error
        self.store.record_activity(
            "production_incident_degraded",
            {
                "signal_id": receipt["signal_id"], "capability": receipt["capability"],
                "severity": receipt["severity"], "receipt_id": receipt["receipt_id"],
            },
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED", "reason": "production_incident_degraded",
            "required_action": "HUMAN_TAKEOVER", "production_ready": False,
            "formal_legal_conclusion": False, "incident_receipt": receipt,
        }

    def accept_defect_gap(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "matter_id", "run_id", "defect_id", "decision_ref"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("accept_defect_gap_fields_not_closed")
        for field in ("matter_id", "run_id", "defect_id", "decision_ref"):
            if not isinstance(command[field], str) or not command[field].strip():
                raise ValueError("accept_defect_gap_identity_invalid")
        defect = self.defects.accept_gap(
            command["matter_id"], command["run_id"], command["defect_id"],
            decision_ref=command["decision_ref"],
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED", "defect": defect,
        }

    def _verify_material_manifest_ref(self, reference: str | None, matter_id: str) -> None:
        self.store.verify_material_manifest_ref(reference, matter_id)
