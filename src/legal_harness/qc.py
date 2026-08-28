"""Three closed QC planes over the single MatterStore DefectRegistry."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .state.matter_store import MatterStore


ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "rules" / "qc-policy.json"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id(prefix: str, value: dict[str, Any]) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"{prefix}-{hashlib.sha256(encoded).hexdigest()[:24]}"


def load_qc_policy() -> dict[str, Any]:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    if set(policy) != {
        "schema_version", "planes", "outputs", "blocking_statuses", "blocking_severities",
        "accepted_gap_severity", "plane_scope", "formal_required_planes", "nonformal_required_planes",
    }:
        raise ValueError("qc_policy_fields_invalid")
    if policy["schema_version"] != "1.0" or set(policy["planes"]) != {
        "runtime_integrity", "substance_qc", "document_check"
    }:
        raise ValueError("qc_policy_invalid")
    return policy


class DefectRegistry:
    """Only Core may change an Agent-opened defect after intake."""

    def __init__(self, store: MatterStore) -> None:
        self.store = store

    def list(self, matter_id: str) -> list[dict[str, Any]]:
        return self.store.defects(matter_id)

    def begin_repair(self, matter_id: str, defect_id: str, *, owner_capability: str) -> dict[str, Any]:
        defect = next((item for item in self.list(matter_id) if item["defect_id"] == defect_id), None)
        if defect is None or defect["owner_capability"] != owner_capability:
            raise ValueError("defect_repair_owner_invalid")
        return self.store.transition_defect(
            matter_id, defect_id, "IN_REPAIR", actor=f"core:{owner_capability}"
        )

    def fix(
        self, matter_id: str, run_id: str, defect_id: str, *, owner_capability: str,
        fix_artifact_ref: str, evidence_refs: list[str],
    ) -> dict[str, Any]:
        defect = next((item for item in self.list(matter_id) if item["defect_id"] == defect_id), None)
        if defect is None or defect["owner_capability"] != owner_capability:
            raise ValueError("defect_fix_owner_invalid")
        return self.store.transition_defect(
            matter_id, defect_id, "FIXED", actor=f"core:{owner_capability}",
            fix_artifact_ref=fix_artifact_ref, evidence_refs=evidence_refs, run_id=run_id,
        )

    def accept_gap(
        self, matter_id: str, run_id: str, defect_id: str, *, decision_ref: str,
    ) -> dict[str, Any]:
        return self.store.transition_defect(
            matter_id, defect_id, "ACCEPTED_GAP", actor=decision_ref,
            run_id=run_id, decision_ref=decision_ref,
        )


class QCService:
    def __init__(self, store: MatterStore) -> None:
        self.store = store
        self.policy = load_qc_policy()

    def required_planes(self, output_type: str) -> list[str]:
        if output_type not in self.policy["outputs"]:
            raise ValueError("qc_output_type_invalid")
        key = "formal_required_planes" if output_type == "formal_document" else "nonformal_required_planes"
        return list(self.policy[key])

    def _receipt_key(self) -> bytes:
        try:
            key = (self.store.state_root / "credentials/qc-receipt-verification.key").read_bytes()
        except OSError as error:
            raise ValueError("qc_receipt_verification_key_unavailable") from error
        if len(key) < 32:
            raise ValueError("qc_receipt_verification_key_invalid")
        return key

    def evaluate(self, run_id: str, plane: str, artifact_refs: list[str]) -> dict[str, Any]:
        run = self.store.run(run_id)
        if plane not in self.required_planes(run["output_type"]):
            raise ValueError("qc_plane_not_applicable")
        assessment = self.store.evaluate_qc_state(run_id, plane, artifact_refs)
        payload = {
            "schema_version": "1.0", "matter_id": run["matter_id"], "run_id": run_id,
            "plane": plane, "output_type": run["output_type"], "graph_hash": run["graph_hash"],
            "status": assessment["status"],
            "blocking_defect_ids": assessment["blocking_defect_ids"],
            "checked_defect_ids": assessment["checked_defect_ids"],
            "artifact_refs": list(dict.fromkeys(artifact_refs)), "checked_at": _now(),
            "qc_basis_hash": assessment["qc_basis_hash"],
        }
        payload["receipt_id"] = _id("qc", payload)
        payload["receipt_hmac"] = ""
        payload["receipt_hmac"] = hmac.new(
            self._receipt_key(),
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return self.store.record_qc_receipt(payload)
