"""Core application boundary over the single state authority (LHRP-1).

Host-specific composition (WorkBuddy probe, broker, importer) is injected via
probe_provider / event_importer_factory by the Target or legacy composition;
the Core never imports host or adapter modules.

SPLIT-LOCAL-3: no activation ledger, no self-built keys and no global
readiness gate. Work proceeds in the best available execution mode — a
qualified host with real sub-sessions when present, otherwise the main
session — and the mode actually used is recorded honestly. A local gap only
affects the parts that depend on it; it never licenses fabricating results.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from ..contracts.contract_validation import validate_target_public_request
from ..business.delivery import BusinessDeliveryService
from ..business.inputs import BusinessTaskInput
from ..business.units import HarnessUnits
from ..experience import PersonalLayer
from ..finalization import FinalizationService
from ..knowledge_packs import KnowledgePackService
from ..state.matter_store import MatterStore
from ..manuals import ManualService
from ..orchestration.manual_bundle import ManualBundle
from ..providers import HolidayCalendarPort, KnowledgeProviderPort, ProviderHub, load_cas_json
from ..qc import DefectRegistry, QCService
from ..runtime.dispatch import RuntimeDispatchService
from ..runtime.evidence import RuntimeEvidenceImporter
from ..runtime.protocol import CanonicalRuntimeEvent, canonical_json


ROOT = Path(__file__).resolve().parents[3]


class ApplicationService:
    def __init__(
        self, state_root: Path, *,
        material_root: Path | None = None,
        knowledge_provider: KnowledgeProviderPort | None = None,
        holiday_calendar: HolidayCalendarPort | None = None,
        runtime_adapter: Any | None = None,
        probe_provider: Callable[[], Any] | None = None,
        event_importer_factory: Callable[[], Any] | None = None,
        dispatch_broker: Callable[..., dict[str, Any]] | None = None,
        jc_adapter: Any | None = None,
    ) -> None:
        self.store = MatterStore(state_root)
        # Runtime Adapter Port injection point (LHRP-1).
        self.runtime_adapter = runtime_adapter
        self._probe_provider = probe_provider
        self._event_importer_factory = event_importer_factory
        self._dispatch_broker = dispatch_broker
        # Route-1: the JC consumer adapter is injected by the composition
        # root; without one, business dispatch reports honestly that no JC
        # path is composed (never a fabricated evaluation).
        self.jc_adapter = jc_adapter
        self.business_delivery = (
            BusinessDeliveryService(self.store, jc_adapter) if jc_adapter is not None else None
        )
        # request-scoped HostProbe cache: one probe per ApplicationService call
        # window; dispatch always re-probes when a host is used.
        self._probe_cache: tuple[Any, float] | None = None
        self.providers = ProviderHub(
            self.store, material_root=material_root, knowledge_provider=knowledge_provider,
            holiday_calendar=holiday_calendar,
        )
        self.manuals = ManualService(state_root)
        self.packs = KnowledgePackService(state_root)
        self.experience = PersonalLayer(self.packs)
        self.defects = DefectRegistry(self.store)
        self.qc = QCService(self.store)
        self.finalization = FinalizationService(self.store)
        self.units = HarnessUnits(self.store)
        self._dispatch_service = RuntimeDispatchService(self.store)
        # persona activation is held by the host (bridge settings, freeze
        # ruling 8); the composition injects a reader for the active bundle.
        self.experience.attach_persona_reader(None)

    def set_persona_bundle_reader(
        self, reader: Callable[[], dict[str, Any] | None] | None,
    ) -> None:
        """Compose the optional 06 persona consumption (absent = no persona)."""
        self.experience.attach_persona_reader(reader)

    def _probe(self, *, use_cache: bool = True) -> Any:
        """Runtime-neutral probe; provider injected by composition.

        A probe failure means "no qualified host sub-sessions", which selects
        main-session execution; it never blocks work by itself.
        """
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
            return None
        self._probe_cache = (probe, time.monotonic())
        return probe

    def execution_context(self) -> dict[str, Any]:
        """Informational: which execution mode this call window will use."""
        try:
            probe = self._probe()
        except Exception:  # noqa: BLE001 - any probe failure means no host
            probe = None
        if probe is not None and getattr(probe, "ready", False):
            return {"execution_mode": "host_subsession", "host_probe": probe.as_dict()}
        return {
            "execution_mode": "main_session",
            "host_probe": probe.as_dict() if probe is not None else None,
        }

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
        self.store.create_matter(str(request["matter_id"]), str(request["matter_profile_ref"]))
        plan = self.store.propose_initial_task_plan(request)
        if plan["status"] == "proposed_task":
            if request["interaction_mode"] == "RUN_TO_COMPLETE":
                # "直接给完整预审稿" is itself the task basis: the user's
                # instruction to run to completion confirms the initial plan
                # instead of stalling on another signature (§8).
                decision = self._auto_confirm_decision(plan)
                outcome = self.store.decide_task_plan(decision)
                if outcome["status"] != "APPROVED":
                    raise ValueError(f"run_to_complete_auto_confirmation_failed:{outcome['status']}")
                run = self.store.start_run(request, approved_plan_id=plan["plan_id"])
                response = self._run_start_response(run)
                response["task_plan_auto_confirmed"] = True
                return response
            return self._task_decision_response(plan, reason="initial_task_plan_confirmation_required")
        if plan["status"] == "rejected":
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "CLOSED_BLOCK", "reason": "task_plan_rejected",
                "production_ready": False, "formal_legal_conclusion": False,
                "task_plan": plan,
            }
        run = self.store.start_run(request, approved_plan_id=plan["plan_id"])
        return self._run_start_response(run)

    def decide_task_plan(self, decision: dict[str, Any]) -> dict[str, Any]:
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

    def _auto_confirm_decision(self, plan: dict[str, Any]) -> dict[str, Any]:
        import hashlib
        import secrets
        from datetime import UTC, datetime, timedelta

        decided_at = datetime.now(UTC)
        unsigned = {
            "schema_version": "1.0",
            "receipt_id": "auto-" + secrets.token_hex(16),
            "plan_id": plan["plan_id"],
            "matter_id": plan["matter_id"],
            "run_id": plan["source_run_id"],
            "plan_revision": plan["plan_revision"],
            "graph_revision": plan["graph_revision"],
            "proposed_tasks_hash": plan["proposed_tasks_hash"],
            "decision": "CONFIRM_INITIAL",
            "revised_tasks": [],
            "user_message_hash": hashlib.sha256(
                "run_to_complete:auto-confirmation".encode("utf-8"),
            ).hexdigest(),
            "user_subject": "run_to_complete",
            "nonce": secrets.token_urlsafe(24),
            "decided_at": decided_at.isoformat(),
            "expires_at": (decided_at + timedelta(minutes=10)).isoformat(),
        }
        return unsigned | {
            "decision_sha256": hashlib.sha256(canonical_json(unsigned)).hexdigest(),
        }

    def _run_start_response(self, run: dict[str, Any]) -> dict[str, Any]:
        nodes = self.store.nodes(run["run_id"])
        roles = list(dict.fromkeys(node["role_id"] for node in nodes))
        context = self.execution_context()
        try:
            manual_readiness = self.manuals.readiness()
        except Exception:  # noqa: BLE001 - informational only
            manual_readiness = {"status": "CLOSED_BLOCK", "reason": "manual_readiness_unavailable"}
        open_gaps: list[str] = []
        if manual_readiness.get("status") != "PASS":
            open_gaps.append(f"manuals:{manual_readiness.get('reason')}")
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED",
            "reason": None,
            "dispatch_ready": True,
            "execution_mode": context["execution_mode"],
            "host_probe": context["host_probe"],
            "manual_readiness": manual_readiness,
            "open_gaps": open_gaps,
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
        return {"status": "ACCEPTED", "run": self.store.advance_round(run_id)}

    def next_dispatch(self, run_id: str) -> dict[str, Any]:
        pending_plan = self.store.pending_task_plan(run_id)
        if pending_plan is not None:
            return self._task_decision_response(pending_plan, reason="task_plan_confirmation_required")
        if self.store.run(run_id)["status"] == "WAITING_USER":
            return {"status": "CLOSED_BLOCK", "reason": "task_plan_state_inconsistent", "run_id": run_id}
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
        context = self.execution_context()
        return {"status": "ACCEPTED", "execution_mode": context["execution_mode"]} | self._dispatch_broker(
            run_id, ready["node_id"],
            input_refs=self._node_inputs_with_personal_layer(run_id, ready),
        )

    def _node_inputs_with_personal_layer(self, run_id: str, node: dict[str, Any]) -> list[str]:
        """Store refs plus the personal layer's descriptors for this role (§6).

        The descriptor carries short selection info only — bodies are read
        on demand through read_pack_record. An empty personal layer is
        recorded as such; it never masquerades as loaded experience.
        """
        refs = self.store.node_input_refs(run_id, node["node_id"])
        try:
            run = self.store.run(run_id)
            objective = str(json.loads(run["request_json"]).get("objective") or "")
        except (KeyError, ValueError):
            objective = ""
        keywords = tuple(part for part in objective.replace("，", " ").replace(",", " ").split() if len(part) >= 2)
        descriptor = self.experience.inputs_for_node(
            node["role_id"], keywords=keywords,
        )
        payload = {
            "schema_version": "1.0", "kind": "personal_layer_inputs",
            "run_id": run_id, "node_id": node["node_id"], "role_id": node["role_id"],
            **descriptor,
        }
        sha256 = str(self.store.cas.put_bytes(canonical_json(payload))["sha256"])
        self.store.record_provenance(sha256, "PERSONAL_PACK")
        return list(dict.fromkeys([*refs, f"cas://{sha256}"]))

    def search_packs(self, query: str, *, kind: str | None = None, pack_id: str | None = None) -> dict[str, Any]:
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            **({"status": "PASS", "results": self.packs.search(query, kind=kind, pack_id=pack_id)}
               if query.strip() else {"status": "FAIL", "reason": "pack_search_query_required"}),
        }

    def read_pack_record(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "node_id", "reference"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("pack_read_command_fields_not_closed")
        result = self.packs.read_record(command["reference"])
        content_sha256 = str(self.store.cas.put_bytes(result["body"].encode("utf-8"))["sha256"])
        self.store.record_provenance(content_sha256, "PERSONAL_PACK")
        return result | {
            "content_ref": f"cas://{content_sha256}",
            "read_at_context": {"run_id": command["run_id"], "node_id": command["node_id"]},
        }

    def evaluate_qc(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "plane", "artifact_refs"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("qc_command_fields_not_closed")
        if not isinstance(command["run_id"], str) or not command["run_id"].strip():
            raise ValueError("qc_command_run_id_invalid")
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
        return self.finalization.prepare_formal(
            command["run_id"], command["document_type"], command["output_name"], command["fills_ref"],
            qc_receipt_refs=command["qc_receipt_refs"], forbidden_values=command["forbidden_values"],
        )

    def commit_formal(self, command: dict[str, Any]) -> dict[str, Any]:
        expected = {"schema_version", "run_id", "forbidden_values"}
        if not isinstance(command, dict) or set(command) != expected or command.get("schema_version") != "1.0":
            raise ValueError("formal_commit_fields_not_closed")
        if not isinstance(command["forbidden_values"], list) or any(
            not isinstance(value, str) for value in command["forbidden_values"]
        ):
            raise ValueError("formal_commit_forbidden_values_invalid")
        return self.finalization.commit_formal(
            command["run_id"], forbidden_values=command["forbidden_values"],
        )

    def accept_host_result(self, bundle: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or not isinstance(bundle.get("dispatch_id"), str):
            raise ValueError("host_bundle_dispatch_id_invalid")
        dispatch = self.store.host_dispatch(bundle["dispatch_id"])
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

    # ------------------------------------------------------------------
    # Business-root consumer facade (route-1 H01/H07/H09–H11/H14)
    #
    # These are the only paths through which business inputs are selected,
    # dispatched, verified and finished. The input payload always comes from
    # the Core's own snapshot store — a caller cannot hand in a replacement
    # "expected" input at dispatch time.
    # ------------------------------------------------------------------

    _SELECT_BUSINESS_FIELDS = frozenset({
        "schema_version", "matter_id", "business_task_id", "payload",
        "established_by", "expected_current_revision", "run_id",
    })

    def select_business_input(self, command: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(command, dict) or set(command) != self._SELECT_BUSINESS_FIELDS \
                or command.get("schema_version") != "1.0":
            raise ValueError("business_selection_fields_not_closed")
        if command["established_by"] not in {"USER", "RUN_TO_COMPLETE"}:
            raise ValueError("business_selection_basis_invalid")
        snapshot = self.store.record_business_input_snapshot(
            str(command["matter_id"]), str(command["business_task_id"]),
            command["payload"], established_by=command["established_by"],
        )
        selection = self.store.select_business_input(
            str(command["matter_id"]), str(command["business_task_id"]),
            snapshot["snapshot_ref"],
            expected_current_revision=command["expected_current_revision"],
            established_by=command["established_by"],
            run_id=command["run_id"],
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED", "snapshot": snapshot, "selection": selection,
        }

    def dispatch_business_task(
        self,
        run_id: str,
        business_task_id: str,
        *,
        case_bundle: Any,
        issue_queries: list[Any],
    ) -> dict[str, Any]:
        """One Application evaluation over the stored selection (H07/H14)."""
        if self.jc_adapter is None:
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "CLOSED_BLOCK", "reason": "jc_adapter_not_composed",
                "production_ready": False, "formal_legal_conclusion": False,
            }
        run = self.store.run(run_id)
        matter_id = str(run["matter_id"])
        selection = self.store.current_business_selection(matter_id, business_task_id)
        if selection is None:
            raise ValueError("business_selection_required_before_dispatch")
        snapshot = self.store.business_snapshot(selection["snapshot_ref"], matter_id=matter_id)
        task = BusinessTaskInput(
            task_id=business_task_id,
            issue_id=str(snapshot["payload"].get("context", {}).get("issue") or business_task_id),
            requirement_id=str(
                snapshot["payload"].get("requirement", {}).get("requirement_id") or business_task_id
            ),
            profile=str(snapshot["payload"].get("execution_profile", {}).get("profile") or ""),
            input=snapshot["payload"],
            source_refs=[
                str(ref) for ref in snapshot["payload"].get("sources", {}).get("refs", [])
            ],
            selection_ref=selection["snapshot_ref"],
        )
        link = self.store.link_business_run(
            matter_id, run_id, business_task_id,
            harness_contract_version="jc-harness-local/1",
        )
        try:
            result = self.jc_adapter.evaluate_business(
                matter_id, case_bundle, issue_queries, [task],
            )
        except Exception as error:
            reason = getattr(error, "args", (str(error),))[0] if getattr(error, "args", None) else str(error)
            return {
                "schema_version": "1.0", "entrypoint": "legal-harness",
                "status": "CLOSED_BLOCK", "reason": f"jc_business_dispatch_failed:{reason}",
                "capability": getattr(error, "capability", None),
                "production_ready": False, "formal_legal_conclusion": False,
                "link_id": link["link_id"],
            }
        checker = ""
        business_results = result.get("business_results") or []
        if business_results and isinstance(business_results[0], dict):
            checker = str(business_results[0].get("checker_version") or "")
        sealed = self.store.attach_business_run_result(
            link["link_id"], jc_run_ref=str(result.get("run_identity_ref") or link["link_id"]),
            checker_profile=checker, result=result,
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED", "link": sealed,
            "business_results": result.get("business_results"),
        }

    def render_business_delivery(self, run_id: str, business_task_id: str) -> dict[str, Any]:
        if self.business_delivery is None:
            raise RuntimeError("jc_adapter_not_composed")
        matter_id = str(self.store.run(run_id)["matter_id"])
        rendered = self.business_delivery.render_bytes(
            matter_id, business_task_id, run_id=run_id,
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "PASS",
            "artifacts": {
                name: {
                    "sha256": self.store.cas.digest(payload),
                    "length": len(payload),
                }
                for name, payload in rendered.items()
            },
        }

    def verify_business_delivery(self, run_id: str, business_task_id: str) -> dict[str, Any]:
        if self.business_delivery is None:
            raise RuntimeError("jc_adapter_not_composed")
        matter_id = str(self.store.run(run_id)["matter_id"])
        outcome = self.business_delivery.stage_and_verify(matter_id, run_id, business_task_id)
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
        } | outcome

    def finalize_business_delivery(
        self, run_id: str, business_task_id: str, check_id: str,
    ) -> dict[str, Any]:
        if self.business_delivery is None:
            raise RuntimeError("jc_adapter_not_composed")
        matter_id = str(self.store.run(run_id)["matter_id"])
        outcome = self.business_delivery.finalize_delivery(
            matter_id, run_id, business_task_id, check_id,
        )
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
        } | outcome

    # ------------------------------------------------------------------
    # Runtime public facades (0b step 9, 单体 §3.1.6/.3.1.7). The bridge
    # calls these names; it never touches store.cas or fabricates canonical
    # completion events itself.
    # ------------------------------------------------------------------

    def runtime_open_dispatch(
        self, run_id: str, node_id: str, *, input_refs: list[str],
        probe_dict: dict[str, Any],
    ) -> dict[str, Any]:
        """Build the canonical dispatch request + ticket + lease (prepare)."""
        return self._dispatch_service.prepare(
            run_id, node_id, input_refs=list(input_refs), probe_dict=probe_dict,
        )

    def runtime_record_transcript(
        self, dispatch_id: str, capability_lease: str, transcript: bytes,
    ) -> dict[str, Any]:
        """Verify the dispatch is open and the lease matches, then write the
        real transcript bytes into CAS. Returns the transcript binding; the
        digest is what canonical events must reference."""
        RuntimeEvidenceImporter(self.store).open_dispatch(dispatch_id, capability_lease)
        stored = self.store.cas.put_bytes(transcript)
        return {
            "transcript_ref": f"cas://{stored['sha256']}",
            "transcript_hash": str(stored["sha256"]),
            "length": len(transcript),
        }

    def runtime_accept_canonical(
        self,
        dispatch_id: str,
        capability_lease: str,
        canonical_events: list[CanonicalRuntimeEvent],
        verified_events: list[tuple[str, dict[str, Any]]],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Verify the canonical event chain and accept (or reject) the host
        result against the sealed evidence triangle."""
        importer = RuntimeEvidenceImporter(self.store)
        dispatch = importer.open_dispatch(dispatch_id, capability_lease)
        importer.verify_canonical_events(dispatch, canonical_events)
        return importer.accept_canonical(
            dispatch, canonical_events, verified_events, result,
        )

    def list_dispatches(
        self,
        run_id: str,
        *,
        matter_id: str,
        after_dispatch_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """§3.1.7 public query: matter-bound, stable order, UI fields only."""
        return self.units.list_dispatches(
            run_id, matter_id=matter_id,
            after_dispatch_id=after_dispatch_id, limit=limit,
        )

    def seed_dispatch_run(self, request: dict[str, Any]) -> dict[str, Any]:
        """Bridge-facing run seeding (M2 F-A): drive the SAME public start
        chain (request validation, materials gate, matter creation, plan,
        start) and surface the first dispatchable node, so the runtime
        facades and dispatches query can be exercised end to end by the
        bridge with synthetic-case inputs. The request must run to complete
        (a seeded run exists to be dispatched, not to wait on a plan
        signature); materials_manifest_ref must be a real accepted manifest."""
        started = self.start(request)
        receipt = started.get("start_receipt")
        if not isinstance(receipt, dict):
            raise ValueError("seed_requires_run_to_complete")
        run_id = str(receipt["run_id"])
        ready = [
            {"node_id": node["node_id"], "role_id": node["role_id"],
             "node_type": node["node_type"], "capability": node["capability"],
             "state": node["state"]}
            for node in self.store.nodes(run_id) if node["state"] == "PENDING"
        ]
        return {
            "schema_version": "1.0", "entrypoint": "legal-harness",
            "status": "ACCEPTED",
            "run_id": run_id, "matter_id": str(receipt["matter_id"]),
            "ready_nodes": ready, "start_receipt": receipt,
        }
