"""SPLIT-LOCAL-3 §6/§8: personal layer selection and RUN_TO_COMPLETE semantics."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/workflow-tools"))
sys.path.insert(0, str(ROOT / "src"))

from harness.application_service import ApplicationService  # noqa: E402
from legal_harness.experience import PersonalLayer  # noqa: E402
from legal_harness.knowledge_packs import KnowledgePackService  # noqa: E402
from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request  # noqa: E402


def personal_pack(root: Path, records: list[dict] | None = None) -> Path:
    manifest = {
        "pack_id": "personal", "version": "1", "kind": "personal_practice",
        "records_path": "records.jsonl",
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    effective = BASE_RECORDS if records is None else records
    (root / "records.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in effective) + "\n",
        encoding="utf-8",
    )
    return root


BASE_RECORDS = [
    {"id": "outline-1", "kind": "method", "title": "本人办案总纲", "source_refs": ["s"],
     "body": "先定争点，再排证据与法源，最后成稿。", "layer": "outline"},
    {"id": "exp-1", "kind": "method", "title": "民间借贷备位主张顺序", "source_refs": ["s"],
     "body": "主攻本金及利息，备位主张违约金。", "applies_to_role": ["case-conductor"],
     "purpose": "pre_review_draft", "route_keys": ["civil_commercial"]},
    {"id": "calc-1", "kind": "method", "title": "内部备算全套方法", "source_refs": ["s"],
     "body": "内部两套核算并行，结果不自动外报。", "applies_to_role": ["intake-evidence-agent"],
     "purpose": "internal_calculation"},
    {"id": "persona-1", "kind": "persona", "title": "本人表达基调", "source_refs": ["s"],
     "body": "克制、留条件、引用原文。"},
    {"id": "example-1", "kind": "expression_example", "title": "起诉状事实段范例",
     "source_refs": ["s"], "body": "范文正文……"},
]


class PersonalLayerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.packs = KnowledgePackService(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _confirmed_layer(self, records: list[dict] | None = None) -> PersonalLayer:
        self.packs.import_pack(personal_pack(self.root / "pack", records or BASE_RECORDS))
        self.packs.confirm("personal", "1")
        return PersonalLayer(self.packs)

    def test_unconfirmed_pack_is_not_active_and_never_claimed(self) -> None:
        self.packs.import_pack(personal_pack(self.root / "pack"))
        layer = PersonalLayer(self.packs)
        self.assertFalse(layer.active())
        status = layer.status()
        self.assertEqual(status["status"], "EMPTY")
        self.assertIn("without claiming personal experience", status["note"])
        self.assertIsNone(layer.outline())

    def test_outline_persona_examples_reach_the_right_roles(self) -> None:
        layer = self._confirmed_layer()
        self.assertTrue(layer.active())
        outline = layer.outline()
        self.assertIsNotNone(outline)
        self.assertEqual(outline["id"], "outline-1")
        conductor = layer.inputs_for_node("case-conductor")
        self.assertEqual(conductor["personal_outline"]["record_id"], "outline-1")
        drafting = layer.inputs_for_node("drafting-agent")
        self.assertEqual([p["record_id"] for p in drafting["persona"]], ["persona-1"])
        self.assertEqual([e["record_id"] for e in drafting["expression_examples"]], ["example-1"])
        intake = layer.inputs_for_node("intake-evidence-agent")
        self.assertEqual([m["record_id"] for m in intake["methods"]], ["calc-1"])

    def test_route_and_purpose_filtering(self) -> None:
        layer = self._confirmed_layer()
        methods = layer.methods_for_role("case-conductor", route_key="criminal")
        self.assertEqual(methods, [])  # exp-1 declares civil_commercial only
        methods = layer.methods_for_role("case-conductor", route_key="civil_commercial")
        self.assertEqual([m["record_id"] for m in methods], ["exp-1"])
        # Drafting never receives internal-calculation-only methods.
        self.assertEqual(layer.methods_for_role("drafting-agent"), [])


class RunToCompleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.service = ApplicationService(Path(self.temporary.name) / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_run_to_complete_auto_confirms_and_starts(self) -> None:
        request = baseline_request(interaction_mode="RUN_TO_COMPLETE", task_id="rtc", matter_id="rtc", materials_manifest_ref=None)
        response = self.service.start(request)
        self.assertEqual(response["status"], "ACCEPTED")
        self.assertTrue(response.get("task_plan_auto_confirmed"))
        self.assertEqual(response["start_receipt"]["run_id"], response["start_receipt"]["run_id"])
        nodes = self.service.status(response["start_receipt"]["run_id"])["nodes"]
        self.assertTrue(nodes)

    def test_guided_still_asks_for_the_plan_decision(self) -> None:
        request = baseline_request(interaction_mode="GUIDED", task_id="guided", matter_id="guided", materials_manifest_ref=None)
        response = self.service.start(request)
        self.assertEqual(response["status"], "NEEDS_TASK_DECISION")
        self.assertNotIn("task_plan_auto_confirmed", response)


class DispatchPersonalInputsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.service = ApplicationService(self.root / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_dispatch_inputs_carry_personal_layer_descriptor(self) -> None:
        packs = KnowledgePackService(self.root / "state")
        packs.import_pack(personal_pack(self.root / "pack"))
        packs.confirm("personal", "1")
        proposal = self.service.start(baseline_request(
            task_id="pl", matter_id="pl", materials_manifest_ref=None,
        ))
        self.assertEqual(proposal["status"], "NEEDS_TASK_DECISION")
        fixture = RuntimeFixture(self.service.store)
        accepted = self.service.decide_task_plan(fixture.confirm_initial_decision(proposal["task_plan"]))
        run_id = accepted["start_receipt"]["run_id"]
        dispatch = self.service.next_dispatch(run_id)
        self.assertEqual(dispatch["status"], "ACCEPTED")
        self.assertTrue(dispatch["ticket"]["input_refs"])
        personal_refs = [
            reference for reference in dispatch["ticket"]["input_refs"]
            if reference.startswith("cas://") and len(reference) == 6 + 64
        ]
        self.assertTrue(personal_refs)
        # The descriptor is a real CAS artifact with personal-pack provenance.
        found = False
        for reference in personal_refs:
            payload = json.loads(self.service.store.cas.read_bytes(reference[6:]))
            if payload.get("kind") == "personal_layer_inputs":
                self.assertEqual(payload["role_id"], dispatch["ticket"]["role_id"])
                self.assertEqual(payload["confirmed_personal_pack"], True)
                found = True
        self.assertTrue(found)


if __name__ == "__main__":
    unittest.main()
