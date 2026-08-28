"""S1 target-contract validation; no legacy request translation."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .generated_contracts import PUBLIC_REQUEST_FIELDS


ROOT = Path(__file__).resolve().parents[3]
CONTRACT_ROOT = ROOT / "rules/contracts"
NODE_RESULT_SCHEMA_PATHS = {
    node_type: CONTRACT_ROOT / f"node-results/{node_type}.schema.json"
    for node_type in (
        "decision_strategy",
        "document_check_and_delivery",
        "draft",
        "issue_frame",
        "material_coverage",
        "recover_law",
        "substance_qc",
        "target_evidence",
        "target_law",
        "targeted_revision",
        "unresolved_law",
    )
}
FORBIDDEN_EXTERNAL_FIELDS = frozenset({"PASS", "pass", "HostEvidence", "host_evidence", "FIXED", "fixed", "active"})
TOOL_OUTPUT = "tool_artifact"
LEGAL_OUTPUTS = frozenset({"fact_inventory", "legal_research", "material_analysis", "formal_document", "decision_brief"})
TARGET_KINDS = frozenset({"issue", "amount", "evidence", "document", "paragraph", "claim"})


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


@lru_cache(maxsize=None)
def _load_schema(path: Path) -> dict[str, Any]:
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("node_result_contract_schema_unavailable") from error
    if not isinstance(schema, dict):
        raise ValueError("node_result_contract_schema_invalid")
    return schema


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return type(value) is bool
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError("node_result_contract_schema_type_unknown")


def _validate_schema(value: Any, schema: dict[str, Any], schema_path: Path, location: str) -> None:
    reference = schema.get("$ref")
    if reference is not None:
        if not isinstance(reference, str) or not reference or "#" in reference or "://" in reference:
            raise ValueError("node_result_contract_schema_ref_invalid")
        target = (schema_path.parent / reference).resolve()
        try:
            target.relative_to(CONTRACT_ROOT.resolve())
        except ValueError as error:
            raise ValueError("node_result_contract_schema_ref_escape") from error
        _validate_schema(value, _load_schema(target), target, location)
        return

    expected_types = schema.get("type")
    if expected_types is not None:
        allowed = [expected_types] if isinstance(expected_types, str) else expected_types
        if (
            not isinstance(allowed, list)
            or not allowed
            or any(not isinstance(expected, str) for expected in allowed)
        ):
            raise ValueError("node_result_contract_schema_type_invalid")
        if not any(_matches_type(value, expected) for expected in allowed):
            raise ValueError(f"node_result_contract_invalid:{location}:type")

    if "const" in schema and value != schema["const"]:
        raise ValueError(f"node_result_contract_invalid:{location}:const")
    if "enum" in schema:
        allowed_values = schema["enum"]
        if not isinstance(allowed_values, list) or value not in allowed_values:
            raise ValueError(f"node_result_contract_invalid:{location}:enum")

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise ValueError("node_result_contract_schema_object_invalid")
        missing = [name for name in required if name not in value]
        if missing:
            raise ValueError(f"node_result_contract_invalid:{location}:required")
        if schema.get("additionalProperties") is False:
            extras = set(value) - set(properties)
            if extras:
                raise ValueError(f"node_result_contract_invalid:{location}:additionalProperties")
        for name, child_schema in properties.items():
            if name in value:
                if not isinstance(child_schema, dict):
                    raise ValueError("node_result_contract_schema_property_invalid")
                _validate_schema(value[name], child_schema, schema_path, f"{location}.{name}")

    if isinstance(value, list):
        minimum_items = schema.get("minItems")
        if minimum_items is not None and len(value) < minimum_items:
            raise ValueError(f"node_result_contract_invalid:{location}:minItems")
        item_schema = schema.get("items")
        if item_schema is not None:
            if not isinstance(item_schema, dict):
                raise ValueError("node_result_contract_schema_items_invalid")
            for index, item in enumerate(value):
                _validate_schema(item, item_schema, schema_path, f"{location}[{index}]")
        if schema.get("uniqueItems") is True:
            canonical = [json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for item in value]
            if len(canonical) != len(set(canonical)):
                raise ValueError(f"node_result_contract_invalid:{location}:uniqueItems")

    if isinstance(value, str):
        minimum_length = schema.get("minLength")
        if minimum_length is not None and len(value) < minimum_length:
            raise ValueError(f"node_result_contract_invalid:{location}:minLength")
        pattern = schema.get("pattern")
        if pattern is not None and (not isinstance(pattern, str) or re.search(pattern, value) is None):
            raise ValueError(f"node_result_contract_invalid:{location}:pattern")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"node_result_contract_invalid:{location}:minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"node_result_contract_invalid:{location}:maximum")


def validate_node_result(node_type: str, result: dict[str, Any]) -> None:
    """Validate one signed Agent result against its exact node-result contract."""

    schema_path = NODE_RESULT_SCHEMA_PATHS.get(node_type)
    if schema_path is None:
        raise ValueError("node_result_contract_unknown_node_type")
    _validate_schema(result, _load_schema(schema_path), schema_path, "$")


def validate_contract_payload(schema_filename: str, value: dict[str, Any]) -> None:
    """Validate one CAS-loaded public contract against its generated closed schema."""

    if not isinstance(schema_filename, str) or Path(schema_filename).name != schema_filename:
        raise ValueError("contract_schema_name_invalid")
    schema_path = CONTRACT_ROOT / schema_filename
    try:
        schema_path.relative_to(CONTRACT_ROOT)
    except ValueError as error:
        raise ValueError("contract_schema_path_invalid") from error
    _validate_schema(value, _load_schema(schema_path), schema_path, "$")


def validate_target_public_request(request: dict[str, Any]) -> None:
    """Validate the post-cutover request boundary without producing runtime state."""

    if not isinstance(request, dict) or set(request) != PUBLIC_REQUEST_FIELDS:
        raise ValueError("request_fields_not_closed")
    if FORBIDDEN_EXTERNAL_FIELDS & set(request):
        raise ValueError("external_authority_field_forbidden")
    if request["schema_version"] != "1.0":
        raise ValueError("request_schema_unsupported")
    for field in ("task_id", "matter_id", "objective"):
        if not _nonempty(request[field]):
            raise ValueError(f"request_{field}_invalid")
    task_type = request["task_type"]
    output_type = request["output_type"]
    mode = request["work_mode"]
    interaction = request["interaction_mode"]
    if task_type not in {"legal", "tool"}:
        raise ValueError("request_task_type_invalid")
    if output_type not in LEGAL_OUTPUTS | {TOOL_OUTPUT}:
        raise ValueError("request_output_type_invalid")
    if mode not in {"FULL_CASE", "TARGETED_ISSUE", "FAST_DELIVERY", "RECOVER_RUN"}:
        raise ValueError("request_work_mode_invalid")
    if interaction not in {"GUIDED", "RUN_TO_COMPLETE", "BENCHMARK"}:
        raise ValueError("request_interaction_mode_invalid")
    deadline_at = request["deadline_at"]
    reserve_minutes = request["delivery_reserve_minutes"]
    if (deadline_at is None) != (reserve_minutes is None):
        raise ValueError("deadline_reserve_pair_required")
    if deadline_at is not None:
        try:
            deadline = datetime.fromisoformat(str(deadline_at))
        except ValueError as error:
            raise ValueError("deadline_at_invalid") from error
        if deadline.tzinfo is None or not isinstance(reserve_minutes, int) or isinstance(reserve_minutes, bool) or reserve_minutes <= 0:
            raise ValueError("deadline_contract_invalid")
    if task_type == "tool":
        if (
            output_type != TOOL_OUTPUT or mode != "FAST_DELIVERY" or interaction != "GUIDED"
            or request["tool_operation"] not in {
                "MATERIAL_INGEST", "KNOWLEDGE_QUERY", "CALCULATE_AMOUNT", "CALCULATE_STATUTORY_DEADLINE",
            }
            or not _nonempty(request["tool_input_ref"])
            or any(request[field] is not None for field in (
                "matter_profile_ref", "materials_manifest_ref", "target_scope", "base_artifact_ref",
                "resume_run_id", "parent_output_contract_ref", "document_contract_ref",
                "benchmark_execution_ref", "deadline_at", "delivery_reserve_minutes",
            ))
        ):
            raise ValueError("tool_request_not_whitelisted_surface")
        return
    if request["tool_operation"] is not None or request["tool_input_ref"] is not None:
        raise ValueError("tool_fields_forbidden_for_legal_request")
    if output_type == TOOL_OUTPUT:
        raise ValueError("legal_output_type_invalid")
    if output_type == "material_analysis" and not _nonempty(request["materials_manifest_ref"]):
        raise ValueError("materials_manifest_ref_required")
    if not _nonempty(request["matter_profile_ref"]):
        raise ValueError("matter_profile_ref_required")
    target = request["target_scope"]
    if target is not None:
        if not isinstance(target, dict) or set(target) != {"kind", "id", "description"}:
            raise ValueError("target_scope_fields_not_closed")
        if target["kind"] not in TARGET_KINDS:
            raise ValueError("target_scope_kind_invalid")
        if not (_nonempty(target["id"]) or _nonempty(target["description"])):
            raise ValueError("target_scope_identity_missing")
    if mode == "TARGETED_ISSUE":
        if target is None:
            raise ValueError("target_scope_required")
        if output_type == "formal_document":
            if target["kind"] not in {"document", "paragraph", "claim"}:
                raise ValueError("targeted_formal_target_forbidden")
            if not _nonempty(request["base_artifact_ref"]):
                raise ValueError("targeted_base_artifact_required")
    elif target is not None:
        raise ValueError("target_scope_forbidden_for_mode")
    if mode == "RECOVER_RUN":
        if not _nonempty(request["resume_run_id"]) or not _nonempty(request["parent_output_contract_ref"]):
            raise ValueError("recover_parent_contract_required")
    elif request["resume_run_id"] is not None or request["parent_output_contract_ref"] is not None:
        raise ValueError("recover_fields_forbidden_for_mode")
    if output_type == "formal_document" and not _nonempty(request["document_contract_ref"]):
        raise ValueError("document_contract_required")
    if output_type != "formal_document" and request["document_contract_ref"] is not None:
        raise ValueError("document_contract_forbidden")
    if interaction == "BENCHMARK":
        if not _nonempty(request["benchmark_execution_ref"]):
            raise ValueError("benchmark_execution_required")
    elif request["benchmark_execution_ref"] is not None:
        raise ValueError("benchmark_execution_forbidden")


def load_validation_matrix(root: Path = ROOT) -> dict[str, Any]:
    return json.loads(
        (root / "rules/generated/mode-output-target-interaction-matrix.json").read_text(encoding="utf-8")
    )
