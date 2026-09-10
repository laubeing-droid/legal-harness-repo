"""Typed business-task input assembly for the ``jc-business-root/1`` bridge.

Harness side of shared/FIELD_CONTRACT.json: build the complete typed
I0 payload (Context, Spec, ModelInputs, Requirement, SelectedSources,
SelectedAssets, ExecutionProfile) from this matter's real working state and
carry it verbatim into JC's authoritative ``business_tasks_v1`` extension.

Hard boundaries enforced here (route-1 plan §2, §5; BC02/BC03):
- amounts, probabilities and thresholds are canonical rational strings;
  float/NaN/Infinity/bool-as-int are rejected, never coerced;
- the caller can never smuggle in an expected answer, a checker callback or
  an approval boolean — those fields are structurally rejected;
- the 20 Context dimensions survive encode→decode unchanged; unknown stays
  unknown and ``not_applicable`` is explicit — nothing is masked into a
  default string;
- world keys are unique atomic strings; position↔key conversion goes through
  an explicit bijection, never positional guessing;
- claims that carry no issue binding stay whole; no guessed slicing.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

# JC remains the semantic owner of the ContextKey; this is the transport
# field list from shared/BRIDGE_CONTRACT.md §2, not a second definition.
CONTEXT_KEYS: tuple[str, ...] = (
    "request", "jurisdiction", "event_time", "decision_time", "procedure",
    "stage", "party", "issue", "scenario", "profile", "law_version",
    "interpretation", "rulepack_version", "engine_version", "model_version",
    "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
)

I0_FIELDS: tuple[str, ...] = (
    "context", "spec", "model", "requirement", "sources", "assets",
    "execution_profile",
)

FORBIDDEN_INPUT_FIELDS = frozenset({
    "expected", "expected_answer", "claimed_analytics", "claimed_result",
    "checker", "checker_callback", "verify_callback", "approved",
    "approval", "signature",
})

RATIONAL_PATTERN = re.compile(r"^-?(0|-?[1-9][0-9]*)(/[1-9][0-9]*)?$")
# Numeric model fields whose values must be rational strings. The model
# payload stays open for JC-declared extensions; anything listed here (or any
# value inside these lists) is quantity-bearing and therefore strict.
RATIONAL_MODEL_SCALARS = frozenset({
    "principal", "P", "per_period", "q", "threshold", "prob_recognized",
    "probability", "p", "amount", "rate", "remaining_principal",
})
RATIONAL_MODEL_LISTS = frozenset({"costs", "grid", "amounts"})
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?)?$")


class BusinessInputError(ValueError):
    pass


def _reject_constant(value: str) -> None:
    raise BusinessInputError(f"business_input_number_invalid:{value}")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BusinessInputError(f"business_input_duplicate_key:{key}")
        result[key] = value
    return result


def validate_rational(value: Any, field_name: str) -> str:
    """Canonical rational string only — no float, no bool, no NaN."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise BusinessInputError(f"business_input_rational_type_invalid:{field_name}")
    if not RATIONAL_PATTERN.match(value):
        raise BusinessInputError(f"business_input_rational_invalid:{field_name}")
    return value


def validate_payload_structure(payload: Mapping[str, Any]) -> None:
    """Full structural validation of a business I0 payload (BC02/BC03/BC04)."""
    if not isinstance(payload, dict):
        raise BusinessInputError("business_input_payload_not_object")
    missing = [name for name in I0_FIELDS if name not in payload]
    if missing:
        raise BusinessInputError(f"business_input_fields_missing:{sorted(missing)}")
    unknown = sorted(set(payload) - set(I0_FIELDS))
    if unknown:
        raise BusinessInputError(f"business_input_fields_unknown:{unknown}")
    _forbidden_fields_scan(payload, path="input")
    _validate_context(payload["context"])
    _validate_model(payload["model"])
    _validate_world_keys(payload)
    for name in ("spec", "requirement", "sources", "assets", "execution_profile"):
        if not isinstance(payload[name], dict):
            raise BusinessInputError(f"business_input_section_invalid:{name}")


def _forbidden_fields_scan(node: Any, *, path: str) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in FORBIDDEN_INPUT_FIELDS:
                raise BusinessInputError(f"business_input_forbidden_field:{path}.{key}")
            _forbidden_fields_scan(value, path=f"{path}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _forbidden_fields_scan(item, path=f"{path}[{index}]")


def _validate_context(context: Any) -> None:
    if not isinstance(context, dict):
        raise BusinessInputError("business_input_context_not_object")
    unknown = sorted(set(context) - set(CONTEXT_KEYS))
    if unknown:
        raise BusinessInputError(f"business_input_context_keys_unknown:{unknown}")
    for key in CONTEXT_KEYS:
        if key not in context:
            raise BusinessInputError(f"business_input_context_key_missing:{key}")
        value = context[key]
        if value is None or isinstance(value, (str, int, list)):
            continue
        raise BusinessInputError(f"business_input_context_value_invalid:{key}")
    for key in ("event_time", "decision_time"):
        value = context[key]
        if isinstance(value, str) and value != "not_applicable" and not ISO_DATE_PATTERN.match(value):
            raise BusinessInputError(f"business_input_date_invalid:{key}")


def _validate_model(model: Any) -> None:
    if not isinstance(model, dict):
        raise BusinessInputError("business_input_model_not_object")
    for name, value in model.items():
        if name in RATIONAL_MODEL_SCALARS:
            validate_rational(value, name)
        elif name in RATIONAL_MODEL_LISTS:
            if not isinstance(value, list) or not value:
                raise BusinessInputError(f"business_input_model_list_invalid:{name}")
            for item in value:
                validate_rational(item, name)


def _validate_world_keys(payload: Mapping[str, Any]) -> None:
    """Unique atomic world keys with an explicit position bijection."""
    model = payload["model"]
    worlds = model.get("worlds")
    if worlds is None:
        return  # profiles without an explicit world table keep JC's authority
    if not isinstance(worlds, list) or not worlds:
        raise BusinessInputError("business_input_worlds_invalid")
    seen: set[str] = set()
    for world in worlds:
        key = world.get("world_key") if isinstance(world, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise BusinessInputError("business_input_world_key_missing")
        if key in seen:
            raise BusinessInputError(f"business_input_world_key_duplicate:{key}")
        seen.add(key)


def world_key_bijection(payload: Mapping[str, Any]) -> list[tuple[int, str]]:
    """Explicit position→key correspondence (BC02); empty when not tabled."""
    worlds = payload["model"].get("worlds") or []
    return [(index, str(world["world_key"])) for index, world in enumerate(worlds)]


def canonical_input_bytes(payload: Mapping[str, Any]) -> bytes:
    """Deterministic wire bytes; parsing them back must reproduce the payload."""
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def encode_input(payload: Mapping[str, Any]) -> bytes:
    validate_payload_structure(payload)
    return canonical_input_bytes(payload)


def decode_input(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(
            raw.decode("utf-8", errors="strict"),
            parse_constant=_reject_constant,
            object_pairs_hook=_no_duplicate_keys,
        )
    except UnicodeDecodeError as error:
        raise BusinessInputError("business_input_bytes_not_utf8") from error
    except json.JSONDecodeError as error:
        raise BusinessInputError("business_input_bytes_not_json") from error
    validate_payload_structure(payload)
    return payload


def input_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_input_bytes(payload)).hexdigest()


@dataclass(frozen=True)
class BusinessTaskInput:
    """One ``business_tasks_v1`` entry (shared/FIELD_CONTRACT.json)."""

    task_id: str
    issue_id: str
    requirement_id: str
    profile: str
    input: dict[str, Any]
    source_refs: list[str] = field(default_factory=list)
    selection_ref: str | None = None

    def __post_init__(self) -> None:
        for name in ("task_id", "issue_id", "requirement_id", "profile"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise BusinessInputError(f"business_task_field_invalid:{name}")
        if not isinstance(self.input, dict):
            raise BusinessInputError("business_task_input_not_object")
        if self.selection_ref is not None and (
            not isinstance(self.selection_ref, str) or not self.selection_ref.startswith("cas://")
        ):
            raise BusinessInputError("business_task_selection_ref_not_cas")
        if not isinstance(self.source_refs, list) or any(
            not isinstance(item, str) or not item.strip() for item in self.source_refs
        ):
            raise BusinessInputError("business_task_source_refs_invalid")
        validate_payload_structure(self.input)

    def as_wire_dict(self) -> dict[str, Any]:
        """The only complete typed payload; nothing stripped, nothing added."""
        wire = {
            "task_id": self.task_id,
            "issue_id": self.issue_id,
            "requirement_id": self.requirement_id,
            "profile": self.profile,
            "input": self.input,
            "source_refs": list(self.source_refs),
        }
        if self.selection_ref is not None:
            wire["selection_ref"] = self.selection_ref
        return wire


def business_tasks_wire(tasks: list[BusinessTaskInput]) -> list[dict[str, Any]]:
    if not tasks:
        raise BusinessInputError("business_tasks_empty")
    seen: set[str] = set()
    for task in tasks:
        if task.task_id in seen:
            raise BusinessInputError(f"business_task_duplicate:{task.task_id}")
        seen.add(task.task_id)
    return [task.as_wire_dict() for task in tasks]
