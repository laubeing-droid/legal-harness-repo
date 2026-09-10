"""Route-1 H02: typed business input assembly (BC01/BC02/BC03/BC04 wire rules)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.business.inputs import (  # noqa: E402
    BusinessInputError,
    BusinessTaskInput,
    decode_input,
    encode_input,
    validate_rational,
)


def full_payload(**model_changes) -> dict:
    context = {key: "not_applicable" for key in (
        "request", "jurisdiction", "event_time", "decision_time", "procedure",
        "stage", "party", "issue", "scenario", "profile", "law_version",
        "interpretation", "rulepack_version", "engine_version", "model_version",
        "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
    )}
    context["issue"] = "issue-principal"
    context["semantic_scope"] = "conditional_principal"
    model = {
        "principal": "1000", "per_period": "300", "prob_recognized": "2/5",
        "threshold": "800", "costs": ["100", "60", "10", "10"],
        "grid": ["600", "850", "1100"],
        "worlds": [
            {"world_key": "recognized_true", "C": "700", "U": "0"},
            {"world_key": "recognized_false", "C": "1000", "U": "0"},
        ],
    }
    model.update(model_changes)
    return {
        "context": context,
        "spec": {"parties": [{"subject_id": "s-a", "role": "creditor"}]},
        "model": model,
        "requirement": {"requirement_id": "req-1", "deliverables": [
            "conditional_principal.txt", "calculation.json",
        ]},
        "sources": {"refs": ["source://1"]},
        "assets": {},
        "execution_profile": {"profile": "conditional_principal/1"},
    }


class RationalRules(unittest.TestCase):
    def test_canonical_rationals_accepted(self) -> None:
        for value in ("0", "1000", "-20", "2/5", "-3/7"):
            self.assertEqual(validate_rational(value, "x"), value)

    def test_float_bool_nan_infinity_rejected(self) -> None:
        for value in (0.5, 1000, True, False, "0.5", "1e3", "NaN", "Infinity", "", " ", "05", "2/-5", "1000.0"):
            with self.assertRaises(BusinessInputError):
                validate_rational(value, "x")


class CodecRoundtrip(unittest.TestCase):
    def test_structural_roundtrip_equal(self) -> None:
        payload = full_payload()
        raw = encode_input(payload)
        decoded = decode_input(raw)
        self.assertEqual(decoded, payload)
        # Re-encode is byte-stable.
        self.assertEqual(encode_input(decoded), raw)

    def test_duplicate_json_key_rejected(self) -> None:
        raw = encode_input(full_payload())
        poisoned = raw.decode("utf-8").replace('"threshold":"800",', '"threshold":"800","threshold":"900",', 1)
        with self.assertRaises(BusinessInputError):
            decode_input(poisoned.encode("utf-8"))

    def test_nan_literal_rejected_on_decode(self) -> None:
        raw = encode_input(full_payload()).decode("utf-8")
        with self.assertRaises(BusinessInputError):
            decode_input(raw.replace('"threshold":"800"', '"threshold":NaN').encode("utf-8"))


class StructuralRules(unittest.TestCase):
    def test_expected_answer_fields_rejected_anywhere(self) -> None:
        for path in ("model", "spec", "execution_profile"):
            payload = full_payload()
            payload[path]["expected"] = "880"
            with self.assertRaises(BusinessInputError):
                encode_input(payload)

    def test_checker_callback_and_approval_rejected(self) -> None:
        payload = full_payload()
        payload["execution_profile"]["checker_callback"] = "hook"
        with self.assertRaises(BusinessInputError):
            encode_input(payload)
        payload = full_payload()
        payload["spec"]["approval"] = True
        with self.assertRaises(BusinessInputError):
            encode_input(payload)

    def test_unknown_context_key_rejected_and_keys_closed(self) -> None:
        payload = full_payload()
        payload["context"]["extra_key"] = "x"
        with self.assertRaises(BusinessInputError):
            encode_input(payload)
        payload = full_payload()
        del payload["context"]["stage"]
        with self.assertRaises(BusinessInputError):
            encode_input(payload)

    def test_bad_date_rejected(self) -> None:
        payload = full_payload()
        payload["context"]["event_time"] = "2026/01/02"
        with self.assertRaises(BusinessInputError):
            encode_input(payload)
        payload = full_payload()
        payload["context"]["event_time"] = "2026-01-02"
        encode_input(payload)  # ISO date passes

    def test_duplicate_world_key_rejected(self) -> None:
        payload = full_payload()
        payload["model"]["worlds"][1]["world_key"] = "recognized_true"
        with self.assertRaises(BusinessInputError):
            encode_input(payload)

    def test_float_amount_in_model_rejected(self) -> None:
        payload = full_payload(principal=1000)
        with self.assertRaises(BusinessInputError):
            encode_input(payload)


class WorldBijection(unittest.TestCase):
    def test_explicit_position_key_pairs(self) -> None:
        from legal_harness.business.inputs import world_key_bijection

        payload = full_payload()
        pairs = world_key_bijection(payload)
        self.assertEqual(pairs, [(0, "recognized_true"), (1, "recognized_false")])
        keys = [key for _, key in pairs]
        self.assertEqual(len(keys), len(set(keys)))


class TaskWire(unittest.TestCase):
    def test_wire_dict_closed_and_stable(self) -> None:
        payload = full_payload()
        task = BusinessTaskInput(
            task_id="t1", issue_id="issue-principal", requirement_id="req-1",
            profile="conditional_principal/1", input=payload,
            source_refs=["source://1"], selection_ref="cas://" + "a" * 64,
        )
        wire = task.as_wire_dict()
        self.assertEqual(set(wire), {
            "task_id", "issue_id", "requirement_id", "profile", "input",
            "source_refs", "selection_ref",
        })
        self.assertEqual(wire["input"], payload)

    def test_duplicate_task_ids_refused(self) -> None:
        from legal_harness.business.inputs import business_tasks_wire

        payload = full_payload()
        tasks = [
            BusinessTaskInput(task_id="t1", issue_id="i", requirement_id="r",
                              profile="p", input=payload),
            BusinessTaskInput(task_id="t1", issue_id="i", requirement_id="r",
                              profile="p", input=payload),
        ]
        with self.assertRaises(BusinessInputError):
            business_tasks_wire(tasks)


if __name__ == "__main__":
    unittest.main()
