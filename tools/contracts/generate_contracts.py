#!/usr/bin/env python3
"""Generate S1 closed schemas and five WorkBuddy role surfaces from two sources."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "rules/contracts/contract-catalog.json"
ROLE_ROOT = ROOT / "rules/role-contracts"
GENERATED_ROOT = ROOT / "rules/generated"
SCHEMA_ROOT = ROOT / "rules/contracts"
PYTHON_OUTPUT = ROOT / "tools/workflow-tools/harness/generated_contracts.py"
TYPESCRIPT_OUTPUT = ROOT / "tools/workflow-tools/harness/generated-contracts.ts"
MATRIX_OUTPUT = ROOT / "rules/generated/mode-output-target-interaction-matrix.json"


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _closed_object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
    }


def _descriptor(value: str) -> dict[str, Any]:
    if value == "version":
        return {"const": "1.0"}
    if value in {"str", "id", "ref"}:
        return {"type": "string", "minLength": 1}
    if value == "unknown_str":
        return {"oneOf": [{"type": "string", "minLength": 1, "not": {"const": "unknown"}}, {"const": "unknown"}]}
    if value == "nullable_str" or value == "nullable_id" or value == "nullable_ref":
        return {"type": ["string", "null"], "minLength": 1}
    if value == "hash" or value == "nullable_hash":
        schema: dict[str, Any] = {"pattern": "^[0-9a-f]{64}$"}
        schema["type"] = ["string", "null"] if value.startswith("nullable") else "string"
        return schema
    if value == "git_hash":
        return {"type": "string", "pattern": "^[0-9a-f]{40,64}$"}
    if value == "nonce":
        return {"type": "string", "pattern": "^[A-Za-z0-9_-]{16,128}$"}
    if value == "datetime":
        return {"type": "string", "format": "date-time"}
    if value == "nullable_datetime":
        return {"type": ["string", "null"], "format": "date-time"}
    if value == "unknown_datetime":
        return {"oneOf": [{"type": "string", "format": "date-time"}, {"const": "unknown"}]}
    if value == "bool":
        return {"type": "boolean"}
    if value == "false":
        return {"const": False}
    if value == "true":
        return {"const": True}
    if value == "int":
        return {"type": "integer"}
    if value == "uint":
        return {"type": "integer", "minimum": 0}
    if value == "positive_int":
        return {"type": "integer", "minimum": 1}
    if value == "nullable_positive_int":
        return {"type": ["integer", "null"], "minimum": 1}
    if value == "nullable_tool_operation":
        return {
            "type": ["string", "null"],
            "enum": ["MATERIAL_INGEST", "KNOWLEDGE_QUERY", "CALCULATE_AMOUNT", "CALCULATE_STATUTORY_DEADLINE", None],
        }
    if value == "number01":
        return {"type": "number", "minimum": 0, "maximum": 1}
    if value == "nullable_number":
        return {"type": ["number", "null"], "minimum": 0, "maximum": 1}
    if value in {"str_list", "id_list", "ref_list", "hash_list", "unknown_str_list"}:
        item = _descriptor("hash" if value == "hash_list" else "unknown_str" if value == "unknown_str_list" else "str")
        return {"type": "array", "items": item, "uniqueItems": True}
    if value == "str_list_nonempty":
        return {"type": "array", "items": _descriptor("str"), "minItems": 1, "uniqueItems": True}
    if value == "str_array_nonempty":
        return {"type": "array", "items": _descriptor("str"), "minItems": 1}
    if value == "ref_list_nonempty":
        return {"type": "array", "items": _descriptor("ref"), "minItems": 1, "uniqueItems": True}
    if value == "hash_list_nonempty":
        return {"type": "array", "items": _descriptor("hash"), "minItems": 1, "uniqueItems": True}
    if value == "gate_report_hashes_44":
        return {"type": "array", "items": _descriptor("hash"), "minItems": 44, "maxItems": 44, "uniqueItems": True}
    if value == "closed_object":
        return _closed_object({}, [])
    if value == "nullable_target":
        target = _closed_object(
            {
                "kind": {"enum": ["issue", "amount", "evidence", "document", "paragraph", "claim"]},
                "id": _descriptor("nullable_id"),
                "description": _descriptor("nullable_str"),
            },
            ["kind", "id", "description"],
        )
        return {"oneOf": [{"type": "null"}, target]}
    if value == "hook_policy":
        return _closed_object(
            {"pre": _descriptor("str_list_nonempty"), "post": _descriptor("str_list_nonempty")},
            ["pre", "post"],
        )
    if value == "diff_entries":
        entry = _closed_object(
            {
                "path": _descriptor("str"),
                "operation": {"enum": ["add", "modify", "delete"]},
                "before_sha256": _descriptor("nullable_hash"),
                "after_sha256": _descriptor("nullable_hash"),
            },
            ["path", "operation", "before_sha256", "after_sha256"],
        )
        return {"type": "array", "items": entry, "minItems": 1}
    if value == "task_plan_items":
        item = _closed_object(
            {
                "task_id": _descriptor("id"),
                "description": _descriptor("str"),
                "source_node_id": _descriptor("nullable_id"),
                "task_kind": {"enum": ["INITIAL_TASK", "PROPOSED_TASK", "RULE_ISSUE"]},
                "issue_id": _descriptor("nullable_id"),
            },
            ["task_id", "description", "source_node_id", "task_kind", "issue_id"],
        )
        return {"type": "array", "items": item, "minItems": 1, "uniqueItems": True}
    if value == "deadline_rule_list":
        return {
            "type": "array", "uniqueItems": True,
            "items": _closed_object(
                {
                    "rule_claim_ref": _descriptor("ref"), "rule_version": _descriptor("id"),
                    "jurisdiction": _descriptor("str"), "effective_from": {"type": "string", "format": "date"},
                    "effective_to": {"type": ["string", "null"], "format": "date"},
                    "duration_days": _descriptor("positive_int"),
                    "counting_mode": _descriptor("enum:CALENDAR_DAYS,BUSINESS_DAYS"),
                    "start_offset_days": _descriptor("uint"), "boundary_inclusive": _descriptor("bool"),
                    "timezone": _descriptor("str"), "holiday_calendar_required": _descriptor("bool"),
                    "authority_source_refs": _descriptor("ref_list_nonempty"),
                },
                [
                    "rule_claim_ref", "rule_version", "jurisdiction", "effective_from", "effective_to",
                    "duration_days", "counting_mode", "start_offset_days", "boundary_inclusive",
                    "timezone", "holiday_calendar_required", "authority_source_refs",
                ],
            ),
        }
    if value == "acceptance_input_rows":
        item = _closed_object(
            {
                "input_id": _descriptor("id"), "owner": _descriptor("id"),
                "release_envelope_hash": _descriptor("hash"), "package_sha256": _descriptor("hash"),
                "owner_key_id": _descriptor("id"), "evidence_hashes": _descriptor("hash_list_nonempty"), "status": {"const": "PASS"},
                "evaluated_at": _descriptor("datetime"), "owner_signature": _descriptor("hash"),
            },
            [
                "input_id", "owner", "release_envelope_hash", "package_sha256",
                "owner_key_id", "evidence_hashes", "status", "evaluated_at", "owner_signature",
            ],
        )
        return {"type": "array", "items": item, "minItems": 1, "uniqueItems": True}
    if value == "acceptance_business_rows":
        item = _closed_object(
            {
                "business": {"enum": [
                    "civil_commercial", "criminal", "administrative_state_compensation",
                    "commercial_arbitration_judicial_review", "enforcement",
                ]},
                "owner": _descriptor("id"), "release_envelope_hash": _descriptor("hash"),
                "package_sha256": _descriptor("hash"), "runtime_manifest_hash": _descriptor("hash"),
                "gold_manifest_hash": _descriptor("hash"), "blind_review_hash": _descriptor("hash"),
                "status": {"const": "PASS"}, "owner_key_id": _descriptor("id"), "evaluated_at": _descriptor("datetime"),
                "owner_signature": _descriptor("hash"),
            },
            [
                "business", "owner", "release_envelope_hash", "package_sha256",
                "runtime_manifest_hash", "gold_manifest_hash", "blind_review_hash",
                "status", "owner_key_id", "evaluated_at", "owner_signature",
            ],
        )
        return {"type": "array", "items": item, "minItems": 5, "maxItems": 5, "uniqueItems": True}
    if value == "acceptance_performance_receipt":
        return _closed_object(
            {
                "owner": _descriptor("id"), "release_envelope_hash": _descriptor("hash"),
                "package_sha256": _descriptor("hash"), "p95_latency_ms": _descriptor("uint"),
                "maximum_p95_latency_ms": _descriptor("uint"), "sample_count": _descriptor("positive_int"),
                "owner_key_id": _descriptor("id"), "evidence_hashes": _descriptor("hash_list_nonempty"), "status": {"const": "PASS"},
                "evaluated_at": _descriptor("datetime"), "owner_signature": _descriptor("hash"),
            },
            [
                "owner", "release_envelope_hash", "package_sha256", "p95_latency_ms",
                "maximum_p95_latency_ms", "sample_count", "owner_key_id", "evidence_hashes", "status",
                "evaluated_at", "owner_signature",
            ],
        )
    if value == "acceptance_cost_receipt":
        return _closed_object(
            {
                "owner": _descriptor("id"), "release_envelope_hash": _descriptor("hash"),
                "package_sha256": _descriptor("hash"), "total_cost_minor": _descriptor("uint"),
                "maximum_cost_minor": _descriptor("uint"), "sample_count": _descriptor("positive_int"),
                "owner_key_id": _descriptor("id"), "evidence_hashes": _descriptor("hash_list_nonempty"), "status": {"const": "PASS"},
                "evaluated_at": _descriptor("datetime"), "owner_signature": _descriptor("hash"),
            },
            [
                "owner", "release_envelope_hash", "package_sha256", "total_cost_minor",
                "maximum_cost_minor", "sample_count", "owner_key_id", "evidence_hashes", "status",
                "evaluated_at", "owner_signature",
            ],
        )
    if value == "acceptance_independent_review":
        return _closed_object(
            {
                "owner": _descriptor("id"), "reviewer_id": _descriptor("id"),
                "release_envelope_hash": _descriptor("hash"), "package_sha256": _descriptor("hash"),
                "decision": {"const": "PASS"}, "owner_key_id": _descriptor("id"), "evidence_hashes": _descriptor("hash_list_nonempty"),
                "evaluated_at": _descriptor("datetime"), "owner_signature": _descriptor("hash"),
            },
            [
                "owner", "reviewer_id", "release_envelope_hash", "package_sha256",
                "decision", "owner_key_id", "evidence_hashes", "evaluated_at", "owner_signature",
            ],
        )
    if value.startswith("enum:"):
        return {"enum": value[5:].split(",")}
    if value.startswith("const:"):
        return {"const": value[6:]}
    if value.startswith("array_ref:"):
        return {"type": "array", "items": {"$ref": value[10:]}}
    raise ValueError(f"unknown_descriptor:{value}")


def _authorization_schema(kind: str, draft: str, filename: str) -> dict[str, Any]:
    properties = {
        "schema_version": _descriptor("version"),
        "authorization_id": _descriptor("id"),
        "authorization_kind": {"const": kind},
        "subject_ref": _descriptor("ref"),
        "user_message_hash": _descriptor("hash"),
        "nonce": _descriptor("nonce"),
        "issued_at": _descriptor("datetime"),
        "expires_at": _descriptor("datetime"),
        "single_use": {"const": True},
        "allowed_paths": _descriptor("str_list_nonempty"),
        "allowed_operations": _descriptor("str_list_nonempty"),
        "revoked_at": _descriptor("unknown_datetime"),
        "status": {"enum": ["ISSUED", "REVOKED"]},
    }
    return {
        "$schema": draft,
        "$id": filename,
        "title": filename.removesuffix(".schema.json"),
        **_closed_object(properties, list(properties)),
    }


def _schema_from_entry(filename: str, entry: dict[str, Any], draft: str) -> dict[str, Any]:
    if "authorization" in entry:
        return _authorization_schema(str(entry["authorization"]), draft, filename)
    properties = {name: _descriptor(descriptor) for name, descriptor in entry["properties"].items()}
    return {
        "$schema": draft,
        "$id": filename,
        "title": filename.removesuffix(".schema.json"),
        **_closed_object(properties, entry["required"]),
    }


def _role_result_schema(role: dict[str, Any], role_hash: str, draft: str) -> dict[str, Any]:
    proposed_task = _closed_object(
        {"task_id": _descriptor("id"), "description": _descriptor("str")},
        ["task_id", "description"],
    )
    payload = _closed_object(
        {
            "issues": {"type": "array", "items": {"$ref": "../issue.schema.json"}},
            "defects": {"type": "array", "items": {"$ref": "../defect.schema.json"}},
            "proposed_tasks": {"type": "array", "items": proposed_task},
            "notes": _descriptor("str_list"),
        },
        ["issues", "defects", "proposed_tasks", "notes"],
    )
    output = _closed_object(
        {"output_kind": _descriptor("id"), "artifact_sha256": _descriptor("hash")},
        ["output_kind", "artifact_sha256"],
    )
    properties = {
        "schema_version": _descriptor("version"),
        "node_id": _descriptor("id"),
        "role_id": {"const": role["role_id"]},
        "role_contract_hash": {"const": role_hash},
        "artifacts": _descriptor("ref_list"),
        "outputs": {"type": "array", "items": output, "minItems": 1, "uniqueItems": True},
        "claims": {"type": "array", "items": {"$ref": "../claim.schema.json"}},
        "payload": payload,
        "open_gaps": _descriptor("str_list"),
    }
    return {
        "$schema": draft,
        "$id": f"node-results/{role['role_id']}.schema.json",
        "title": f"{role['role_id']} node result",
        **_closed_object(properties, list(properties)),
    }


def _agent_markdown(role: dict[str, Any], role_hash: str) -> str:
    tools = ", ".join(role["allowed_tools"])
    lines = [
        "---",
        f"name: {role['role_id']}",
        f"description: {role['description']}",
        f"maxTurns: {role['max_turns']}",
        f"tools: {tools}",
        "---",
        "",
        f"<!-- GENERATED from rules/role-contracts/{role['role_id']}.json; sha256={role_hash} -->",
        "",
        f"你是 WorkBuddy 插件 Agent `{role['role_id']}`。只执行绑定的 NodeTicket。",
        "",
        "## 机器合同",
        "",
        f"- RoleContract hash：`{role_hash}`",
        f"- 节点类型：`{', '.join(role['node_types'])}`",
        f"- 允许工具：`{tools or '无'}`",
        f"- 禁止工具：`{', '.join(role['denied_tools'])}`",
        "- 输入和输出必须匹配票据中的引用及生成的 node result schema。",
        "- 子会话、HostEvidence、票据和结果绑定由宿主 broker/Core 完成；不得从环境变量自证身份。",
        "",
        "## 执行规则",
        "",
    ]
    lines.extend(f"- {instruction}" for instruction in role["instructions"])
    lines.extend(["", "不输出隐藏推理。", ""])
    return "\n".join(lines)


def _matrix(catalog: dict[str, Any]) -> dict[str, Any]:
    policy = catalog["matrix_policy"]
    cases: list[dict[str, Any]] = []
    for mode in policy["modes"]:
        for output in policy["outputs"]:
            for target in policy["targets"]:
                for interaction in policy["interactions"]:
                    valid = not (
                        mode == "TARGETED_ISSUE"
                        and output == "formal_document"
                        and target not in policy["targeted_formal_targets"]
                    )
                    reason = "allowed"
                    if not valid:
                        reason = "targeted_formal_target_forbidden"
                    required = []
                    if mode == "TARGETED_ISSUE":
                        required.append("target_scope")
                        if output == "formal_document" and valid:
                            required.append("base_artifact_ref")
                    if mode == "RECOVER_RUN":
                        required.extend(["resume_run_id", "parent_output_contract_ref"])
                    if output == "formal_document":
                        required.append("document_contract_ref")
                    if interaction == "BENCHMARK":
                        required.append("benchmark_execution_ref")
                    cases.append({
                        "case_id": f"{mode}:{output}:{target}:{interaction}",
                        "work_mode": mode,
                        "output_type": output,
                        "target_kind": target,
                        "interaction_mode": interaction,
                        "expected_valid": valid,
                        "required_refs": sorted(set(required)),
                        "negative_mutation": "remove_required_ref" if valid and required else "inject_forbidden_external_field" if valid else "satisfy_forbidden_combination",
                        "reason": reason,
                    })
    return {"schema_version": "1.0", "dimensions": policy, "case_count": len(cases), "cases": cases}


def build_outputs() -> dict[Path, bytes]:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    draft = catalog["json_schema_draft"]
    outputs: dict[Path, bytes] = {}
    schemas: dict[str, dict[str, Any]] = {}
    for filename, entry in catalog["contracts"].items():
        schemas[filename] = _schema_from_entry(filename, entry, draft)
        outputs[SCHEMA_ROOT / filename] = _json_bytes(schemas[filename])

    role_records: list[dict[str, Any]] = []
    for path in sorted(ROLE_ROOT.glob("*.json")):
        raw = path.read_bytes()
        role = json.loads(raw)
        role_hash = _sha256(raw)
        role_records.append({"role": role, "sha256": role_hash, "source": path.relative_to(ROOT).as_posix()})
        outputs[ROOT / f"agents/{role['role_id']}.md"] = _agent_markdown(role, role_hash).encode("utf-8")
        for node_type in role["node_types"]:
            outputs[SCHEMA_ROOT / f"node-results/{node_type}.schema.json"] = _json_bytes(
                _role_result_schema(role, role_hash, draft)
            )

    role_ids = [record["role"]["role_id"] for record in role_records]
    hooks = {
        record["role"]["role_id"]: record["role"]["hook_policy"] for record in role_records
    }
    tools = {
        record["role"]["role_id"]: {
            "allowed": record["role"]["allowed_tools"],
            "denied": record["role"]["denied_tools"],
        }
        for record in role_records
    }
    matrix = _matrix(catalog)
    outputs[MATRIX_OUTPUT] = _json_bytes(matrix)
    outputs[GENERATED_ROOT / "role-hook-policy.json"] = _json_bytes({"schema_version": "1.0", "roles": hooks})
    outputs[GENERATED_ROOT / "role-tool-policy.json"] = _json_bytes({"schema_version": "1.0", "roles": tools})

    public_fields = list(schemas["public-request.schema.json"]["properties"])
    output_types = schemas["public-request.schema.json"]["properties"]["output_type"]["enum"]
    issue_statuses = schemas["issue.schema.json"]["properties"]["status"]["enum"]
    defect_statuses = schemas["defect.schema.json"]["properties"]["status"]["enum"]
    owner_map = catalog["deliverable_owners"]
    role_hashes = {record["role"]["role_id"]: record["sha256"] for record in role_records}
    python = (
        '"""GENERATED by tools/contracts/generate_contracts.py; do not edit."""\n\n'
        f"PUBLIC_REQUEST_FIELDS = frozenset({public_fields!r})\n"
        f"AGENT_NAMES = {tuple(role_ids)!r}\n"
        f"OUTPUT_TYPES = frozenset({output_types!r})\n"
        f"ISSUE_STATUSES = frozenset({issue_statuses!r})\n"
        f"DEFECT_STATUSES = frozenset({defect_statuses!r})\n"
        f"DELIVERABLE_OWNERS = {owner_map!r}\n"
        f"ROLE_CONTRACT_HASHES = {role_hashes!r}\n"
    )
    outputs[PYTHON_OUTPUT] = python.encode("utf-8")
    typescript = (
        "// GENERATED by tools/contracts/generate_contracts.py; do not edit.\n"
        f"export const AGENT_NAMES = {json.dumps(role_ids)} as const;\n"
        f"export const OUTPUT_TYPES = {json.dumps(output_types)} as const;\n"
        f"export const ISSUE_STATUSES = {json.dumps(issue_statuses)} as const;\n"
        f"export const DEFECT_STATUSES = {json.dumps(defect_statuses)} as const;\n"
        f"export const ROLE_CONTRACT_HASHES = {json.dumps(role_hashes, sort_keys=True)} as const;\n"
    )
    outputs[TYPESCRIPT_OUTPUT] = typescript.encode("utf-8")

    manifest_files = {
        path.relative_to(ROOT).as_posix(): _sha256(content)
        for path, content in sorted(outputs.items(), key=lambda item: item[0].as_posix())
        if path != GENERATED_ROOT / "role-contract-manifest.json"
    }
    manifest = {
        "schema_version": "1.0",
        "source_catalog_sha256": _sha256(CATALOG_PATH.read_bytes()),
        "roles": {
            record["role"]["role_id"]: {
                "source": record["source"], "sha256": record["sha256"]
            }
            for record in role_records
        },
        "generated_files": manifest_files,
    }
    outputs[GENERATED_ROOT / "role-contract-manifest.json"] = _json_bytes(manifest)
    return outputs


def main() -> int:
    outputs = build_outputs()
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    print(f"generated={len(outputs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
