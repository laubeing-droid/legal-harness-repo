"""RuntimeDispatchService: the Core dispatch/ticket boundary (LHRP-1).

Extracted from the legacy HostDispatchBroker. Builds the canonical dispatch
request, NodeTicket and leaf policy, and registers the dispatch in MatterStore.
The sanitization egress gate hooks in here before readable refs are constructed
(U6 activates provenance enforcement; U2 wires the contract).
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .protocol import PROTOCOL_VERSION, CanonicalDispatchRequest

ROOT = Path(__file__).resolve().parents[3]
REQUIREMENT_PROFILES_PATH = ROOT / "rules/runtime-requirement-profiles.json"
DEFAULT_PROFILE_TTL = timedelta(minutes=30)


class RequirementProfileError(ValueError):
    pass


def load_requirement_profiles() -> dict[str, Any]:
    return json.loads(REQUIREMENT_PROFILES_PATH.read_text(encoding="utf-8"))


class RuntimeDispatchService:
    """Core-side dispatch construction. Adapters only translate, never build tickets."""

    def __init__(
        self,
        store: Any,
        *,
        clock: Callable[[], datetime] | None = None,
        provenance_resolver: Callable[[str], str | None] | None = None,
        requirement_profiles: dict[str, Any] | None = None,
    ) -> None:
        self.store = store
        self.clock = clock or (lambda: datetime.now(UTC))
        self.provenance_resolver = provenance_resolver
        self.requirement_profiles = requirement_profiles or load_requirement_profiles()

    def profile_for(self, output_type: str) -> dict[str, Any]:
        profile = self.requirement_profiles.get("profiles", {}).get(output_type)
        if not isinstance(profile, dict):
            raise RequirementProfileError(f"requirement_profile_missing:{output_type}")
        return profile

    def enforce_ref_provenance(self, requirement_profile_id: str, readable_refs: list[str]) -> None:
        """Egress gate hook. Full enforcement activates with CAS provenance (U6)."""
        if self.provenance_resolver is None:
            return
        profile = self.requirement_profiles.get("profiles", {}).get(requirement_profile_id)
        if not isinstance(profile, dict):
            raise RequirementProfileError(f"requirement_profile_missing:{requirement_profile_id}")
        allowed = set(profile.get("allowed_ref_provenance", []))
        for reference in readable_refs:
            provenance = self.provenance_resolver(reference)
            if provenance is None:
                continue  # opaque runtime handle (state://, broker://, test fixtures)
            if provenance not in allowed:
                raise PermissionError(
                    f"EGRESS_GATE_REJECTED:ref_provenance_not_allowed:{provenance}:{reference}"
                )

    def prepare(
        self,
        run_id: str,
        node_id: str,
        *,
        input_refs: list[str],
        probe_dict: dict[str, Any],
    ) -> dict[str, Any]:
        run = self.store.run(run_id)
        knowledge_provider_handle = self.store.knowledge_provider_handle(run["matter_id"])
        if knowledge_provider_handle is not None and knowledge_provider_handle not in input_refs:
            input_refs = [*input_refs, knowledge_provider_handle]
        node = next((value for value in self.store.nodes(run_id) if value["node_id"] == node_id), None)
        if node is None:
            raise KeyError(f"node_not_found:{node_id}")
        from ..contracts.role_contracts import ROLE_CONTRACT_HASHES

        if node["role_id"] not in ROLE_CONTRACT_HASHES:
            raise ValueError("host_dispatch_role_not_registered")
        self.enforce_ref_provenance(run["output_type"], input_refs)
        profile = self.profile_for(run["output_type"])
        lease = secrets.token_hex(32)
        dispatch_id = "dispatch-" + secrets.token_hex(16)
        policy_source = self._tool_policy(node["role_id"])
        leaf_policy = {
            "schema_version": "1.0", "role_id": node["role_id"],
            "allowed_tools": policy_source["allowed"], "denied_tools": policy_source["denied"],
            "readable_refs": input_refs, "writable_root": f"broker://leaf-output/{dispatch_id}",
            "network_access": False, "spawn_agents": False,
        }
        leaf_policy_hash = str(self.store.cas.put_bytes(canonical_json_bytes(leaf_policy))["sha256"])
        ticket = {
            "schema_version": "1.0", "ticket_id": "ticket-" + secrets.token_hex(16),
            "run_id": run_id, "node_id": node_id, "node_type": node["node_type"],
            "capability": node["capability"], "role_id": node["role_id"],
            "role_contract_hash": node["role_contract_hash"], "input_refs": input_refs,
            "required_outputs": json.loads(node["required_outputs_json"]),
            "allowed_tools": policy_source["allowed"], "leaf_policy_ref": f"cas://{leaf_policy_hash}",
            "knowledge_provider_handle": knowledge_provider_handle,
            "status": "dispatched",
        }
        ticket_hash = hashlib.sha256(canonical_json_bytes(ticket)).hexdigest()
        expires_at = (self.clock() + DEFAULT_PROFILE_TTL).isoformat()
        self.store.register_host_dispatch({
            "dispatch_id": dispatch_id, "run_id": run_id, "node_id": node_id,
            "role_id": node["role_id"], "role_contract_hash": node["role_contract_hash"],
            "ticket_hash": ticket_hash, "leaf_policy_hash": leaf_policy_hash,
            "capability_lease_hash": hashlib.sha256(lease.encode("ascii")).hexdigest(),
            "ticket": ticket, "expires_at": expires_at,
        })
        request = CanonicalDispatchRequest(
            dispatch_id=dispatch_id, run_id=run_id, node_id=node_id,
            node_type=node["node_type"], capability=node["capability"],
            role_id=node["role_id"], role_contract_hash=node["role_contract_hash"],
            requirement_profile_id=str(profile.get("profile_id", run["output_type"])),
            readable_refs=tuple(input_refs),
            required_outputs=tuple(ticket["required_outputs"]),
            issued_at=self.clock().isoformat(),
        )
        return {
            "schema_version": "1.0", "protocol_version": PROTOCOL_VERSION,
            "dispatch_id": dispatch_id, "ticket": ticket,
            "ticket_hash": ticket_hash, "capability_lease": lease, "expires_at": expires_at,
            "leaf_policy": leaf_policy, "host_probe": probe_dict,
            "canonical_request": request.as_dict(),
        }

    @staticmethod
    def _tool_policy(role_id: str) -> dict[str, list[str]]:
        policy = json.loads((ROOT / "rules/generated/role-tool-policy.json").read_text(encoding="utf-8"))
        return {
            "allowed": list(policy["roles"][role_id]["allowed"]),
            "denied": list(policy["roles"][role_id]["denied"]),
        }


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
