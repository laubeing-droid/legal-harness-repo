#!/usr/bin/env python3
"""Verify the S1 schema/RoleContract source chain and closed request matrix."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
from harness.contract_validation import validate_target_public_request  # noqa: E402


GENERATOR_PATH = ROOT / "tools/contracts/generate_contracts.py"
EXPECTED_SCHEMAS = {
    "public-request.schema.json", "mode-plan.schema.json", "output-contract.schema.json",
    "document-contract.schema.json", "matter-profile.schema.json", "party.schema.json",
    "representation-profile.schema.json", "procedural-context.schema.json",
    "procedural-event.schema.json", "materials-manifest.schema.json",
    "material-segment.schema.json", "role-contract.schema.json", "host-probe-receipt.schema.json",
    "host-dispatch.schema.json",
    "host-event.schema.json", "host-evidence.schema.json", "leaf-policy.schema.json",
    "node-ticket.schema.json", "claim.schema.json", "issue.schema.json", "defect.schema.json",
    "artifact-manifest.schema.json", "knowledge-snapshot.schema.json",
    "calculation-receipt.schema.json", "statutory-deadline-receipt.schema.json",
    "provider-block-receipt.schema.json",
    "matter-checkpoint.schema.json", "run-state.schema.json", "run-control-response.schema.json",
    "task-plan.schema.json", "task-plan-decision-receipt.schema.json",
    "human-decision-receipt.schema.json", "release-envelope.schema.json", "production-gate-report.schema.json",
    "acceptance-evidence.schema.json",
    "installation-receipt.schema.json", "implementation-authorization.schema.json",
    "installation-authorization.schema.json", "activation-authorization.schema.json",
    "authorization-consumption-receipt.schema.json", "sealed-diff-manifest.schema.json",
    "repository-commit-receipt.schema.json", "activation-command.schema.json",
    "activation-state-receipt.schema.json", "incident-signal.schema.json",
    "incident-state-receipt.schema.json",
    "terminal-result.schema.json", "benchmark-execution.schema.json", "benchmark-gold.schema.json",
    "manual-index-receipt.schema.json", "manual-locator.schema.json",
    "manual-search-request.schema.json", "manual-search-result.schema.json",
    "manual-read-result.schema.json",
    "observation-event.schema.json", "improvement-proposal.schema.json",
    "improvement-decision.schema.json",
    "qc-receipt.schema.json", "visual-check-receipt.schema.json",
    "document-receipt.schema.json",
}
EXPECTED_ROLES = {
    "case-conductor", "intake-evidence-agent", "legal-research-agent",
    "drafting-agent", "adversarial-review-agent",
}


def _load_generator() -> Any:
    spec = importlib.util.spec_from_file_location("s1_contract_generator", GENERATOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("generator_import_failed")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _walk_closed(value: Any, location: str, errors: list[str]) -> None:
    if isinstance(value, dict):
        if value.get("type") == "object" and value.get("additionalProperties") is not False:
            errors.append(f"object_not_closed:{location}")
        for key, item in value.items():
            _walk_closed(item, f"{location}/{key}", errors)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk_closed(item, f"{location}/{index}", errors)


def _walk_refs(value: Any, source: Path, errors: list[str]) -> None:
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and not ref.startswith(("#", "https://")):
            target = (source.parent / ref.split("#", 1)[0]).resolve()
            if not target.is_file():
                errors.append(f"schema_ref_missing:{source.relative_to(ROOT)}:{ref}")
        for item in value.values():
            _walk_refs(item, source, errors)
    elif isinstance(value, list):
        for item in value:
            _walk_refs(item, source, errors)


def _request_for(row: dict[str, Any]) -> dict[str, Any]:
    mode = row["work_mode"]
    output = row["output_type"]
    interaction = row["interaction_mode"]
    target = None
    if mode == "TARGETED_ISSUE":
        target = {"kind": row["target_kind"], "id": "target-1", "description": None}
    return {
        "schema_version": "1.0", "task_id": "task-1", "matter_id": "matter-1",
        "task_type": "legal", "work_mode": mode, "output_type": output,
        "interaction_mode": interaction, "objective": "contract matrix",
        "matter_profile_ref": "cas://matter-profile", "materials_manifest_ref": "cas://materials",
        "target_scope": target,
        "base_artifact_ref": "cas://base" if mode == "TARGETED_ISSUE" and output == "formal_document" else None,
        "resume_run_id": "run-parent" if mode == "RECOVER_RUN" else None,
        "parent_output_contract_ref": "cas://parent-output" if mode == "RECOVER_RUN" else None,
        "document_contract_ref": "cas://document" if output == "formal_document" else None,
        "benchmark_execution_ref": "cas://benchmark-execution" if interaction == "BENCHMARK" else None,
        "deadline_at": None, "delivery_reserve_minutes": None,
        "tool_operation": None, "tool_input_ref": None,
    }


def main() -> int:
    errors: list[str] = []
    catalog = json.loads((ROOT / "rules/contracts/contract-catalog.json").read_text(encoding="utf-8"))
    if set(catalog.get("contracts", {})) != EXPECTED_SCHEMAS:
        errors.append("schema_catalog_set_not_closed")
    generator = _load_generator()
    expected_outputs = generator.build_outputs()
    for path, expected in expected_outputs.items():
        if not path.is_file() or path.read_bytes() != expected:
            errors.append(f"generated_output_drift:{path.relative_to(ROOT)}")

    schema_paths = [ROOT / "rules/contracts" / name for name in EXPECTED_SCHEMAS]
    schema_paths.extend((ROOT / "rules/contracts/node-results").glob("*.schema.json"))
    for path in schema_paths:
        if not path.is_file():
            errors.append(f"schema_missing:{path.relative_to(ROOT)}")
            continue
        schema = json.loads(path.read_text(encoding="utf-8"))
        if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            errors.append(f"schema_draft_invalid:{path.relative_to(ROOT)}")
        if schema.get("additionalProperties") is not False:
            errors.append(f"schema_root_not_closed:{path.relative_to(ROOT)}")
        version = schema.get("properties", {}).get("schema_version")
        if version != {"const": "1.0"}:
            errors.append(f"schema_version_not_explicit:{path.relative_to(ROOT)}")
        _walk_closed(schema, path.relative_to(ROOT).as_posix(), errors)
        _walk_refs(schema, path, errors)

    role_paths = sorted((ROOT / "rules/role-contracts").glob("*.json"))
    if {path.stem for path in role_paths} != EXPECTED_ROLES:
        errors.append("role_contract_set_not_closed")
    for path in role_paths:
        role = json.loads(path.read_text(encoding="utf-8"))
        if set(role) != {
            "schema_version", "role_id", "description", "node_types", "inputs", "outputs",
            "allowed_tools", "denied_tools", "hook_policy", "max_turns", "instructions",
        }:
            errors.append(f"role_fields_not_closed:{path.stem}")
        if set(role.get("allowed_tools", [])) & set(role.get("denied_tools", [])):
            errors.append(f"role_tool_policy_overlap:{path.stem}")
        if "general-purpose" in json.dumps(role, ensure_ascii=False):
            errors.append(f"generic_agent_transport_in_role:{path.stem}")

    matrix = json.loads((ROOT / "rules/generated/mode-output-target-interaction-matrix.json").read_text(encoding="utf-8"))
    catalog = json.loads((ROOT / "rules/contracts/contract-catalog.json").read_text(encoding="utf-8"))
    policy = catalog["matrix_policy"]
    policy_sha256 = hashlib.sha256(json.dumps(
        policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    if matrix.get("policy_sha256") != policy_sha256:
        errors.append("matrix_policy_binding_drift")
    expected_cases = {
        f"{mode}:{output}:{target}:{interaction}"
        for mode in policy["modes"] for output in policy["outputs"]
        for target in policy["targets"] for interaction in policy["interactions"]
    }
    case_ids = matrix.get("case_ids", [])
    negatives = {row["case_id"]: row["reason"] for row in matrix.get("negative_cases", [])}
    if (
        matrix.get("case_count") != len(expected_cases)
        or len(case_ids) != len(expected_cases)
        or set(case_ids) != expected_cases
        or set(negatives) - expected_cases
    ):
        errors.append("matrix_cardinality_invalid")
    for case_id in case_ids:
        mode, output, target, interaction = case_id.split(":")
        row = {
            "work_mode": mode, "output_type": output,
            "target_kind": target, "interaction_mode": interaction,
        }
        request = _request_for(row)
        rejected = False
        try:
            validate_target_public_request(request)
        except ValueError:
            rejected = True
        expected_rejected = case_id in negatives
        if rejected != expected_rejected:
            errors.append(f"matrix_expectation_mismatch:{case_id}")
        if not expected_rejected:
            negative = dict(request)
            negative["PASS"] = True
            try:
                validate_target_public_request(negative)
            except ValueError:
                pass
            else:
                errors.append(f"matrix_negative_accepted:{case_id}")

    benchmark_execution = (ROOT / "rules/contracts/benchmark-execution.schema.json").read_text(encoding="utf-8")
    benchmark_gold = (ROOT / "rules/contracts/benchmark-gold.schema.json").read_text(encoding="utf-8")
    if any(term in benchmark_execution for term in ("expected_claims", "expected_issues", "expected_defects", "rubric_ref")):
        errors.append("benchmark_answer_leakage")
    if "materials_manifest_ref" in benchmark_gold:
        errors.append("benchmark_gold_contains_runner_materials")

    required_runtime_fields = {
        "task-plan.schema.json": {"task_items"},
        "qc-receipt.schema.json": {"graph_hash"},
        "document-receipt.schema.json": {
            "privacy_check_hash", "privacy_checked_value_count",
            "document_contract_ref", "document_contract_hash",
        },
        "visual-check-receipt.schema.json": {
            "run_id", "preparation_hmac", "privacy_check_hash", "document_contract_hash",
        },
    }
    for filename, fields in required_runtime_fields.items():
        schema = json.loads((ROOT / "rules/contracts" / filename).read_text(encoding="utf-8"))
        missing = fields - set(schema.get("required", []))
        if missing:
            errors.append(f"runtime_schema_fields_missing:{filename}:{sorted(missing)}")
    document_contract = json.loads((ROOT / "rules/contracts/document-contract.schema.json").read_text(encoding="utf-8"))
    if "production_ready" in document_contract.get("properties", {}) or "production_ready" in document_contract.get("required", []):
        errors.append("document_contract_derived_readiness_forbidden")
    human_decision = json.loads((ROOT / "rules/contracts/human-decision-receipt.schema.json").read_text(encoding="utf-8"))
    human_fields = {
        "schema_version", "receipt_id", "decision_kind", "matter_id", "run_id",
        "defect_id", "decision", "user_message_hash", "nonce", "issued_at",
        "expires_at", "single_use", "host_signature",
    }
    if set(human_decision.get("required", [])) != human_fields:
        errors.append("human_decision_receipt_fields_not_exact")
    if human_decision.get("properties", {}).get("decision") != {"const": "ACCEPTED_GAP"}:
        errors.append("human_decision_accept_gap_binding_missing")
    for path in (ROOT / "rules/contracts/node-results").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        outputs = schema.get("properties", {}).get("outputs", {})
        if "outputs" not in schema.get("required", []) or outputs.get("minItems") != 1:
            errors.append(f"node_result_outputs_not_required:{path.name}")

    mirror_patterns = {
        r"^REQUEST_FIELDS\s*=": ROOT / "tools/workflow-tools/harness/contracts.py",
    }
    for pattern, path in mirror_patterns.items():
        if re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE):
            errors.append(f"hand_maintained_mirror_present:{path.relative_to(ROOT)}:{pattern}")

    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        print(f"Summary: {len(errors)} blocking error(s)")
        return 1
    print(f"[OK] {len(schema_paths)} closed schemas; 5 RoleContracts; 360 positive/negative matrix rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
