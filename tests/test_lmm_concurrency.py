"""H-06: real two-PROCESS concurrency on the public revision/finalization
entry — not a double serial fold of one list.

Two independent OS processes (multiprocessing spawn, never threads) hit the
same matter/artifact/base revision through the public APIs:

* ``MatterStore.select_business_input`` with the same
  ``expected_current_revision`` — exactly one wins, the loser gets an
  explainable conflict, a late writer cannot overwrite the newer revision,
  and a serialized retry on the live revision succeeds;
* ``FinalizationService.commit_formal`` on the same prepared run — a unique
  terminal result, one delivered file, DB/CAS/file digests consistent;
* a hard process kill between the staging rename and the terminal commit —
  recovery completes from the delivered file without a second terminal.

The existing atomic mechanisms are NOT redesigned: a failure only narrows
the actual race window it demonstrated.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FORBIDDEN = ["h06-prior-client-marker"]
JOIN_TIMEOUT = 120


@contextlib.contextmanager
def _spawn_without_main_fixup():
    """Let spawn children skip the ``__main__`` re-execution fixup.

    Under ``python -m unittest`` the runner module is ``__main__``; the
    default spawn preparation would re-execute it inside every child (the
    documented unsafe-main-module hazard). The workers here live in this
    importable test module, so advertising a main module to the children is
    unnecessary — it is suppressed for the spawn window and restored after.
    """
    main = sys.modules.get("__main__")
    if main is None:
        yield
        return
    saved_spec = getattr(main, "__spec__", None)
    saved_file = getattr(main, "__file__", None)
    main.__spec__ = None
    if saved_file is not None:
        try:
            del main.__file__
        except AttributeError:
            main.__file__ = None
    try:
        yield
    finally:
        main.__spec__ = saved_spec
        if saved_file is not None:
            main.__file__ = saved_file


def _business_payload(threshold: str = "800") -> dict[str, object]:
    context = {key: "not_applicable" for key in (
        "request", "jurisdiction", "event_time", "decision_time", "procedure",
        "stage", "party", "issue", "scenario", "profile", "law_version",
        "interpretation", "rulepack_version", "engine_version", "model_version",
        "evidence_version", "target", "semantic_scope", "assumptions", "max_depth",
    )}
    return {
        "context": context,
        "spec": {"parties": ["甲", "乙"]},
        "model": {"principal": "1000", "threshold": threshold},
        "requirement": {"requirement_id": "req-1"},
        "sources": {}, "assets": {},
        "execution_profile": {"profile": "conditional_principal/1"},
    }


# ---------------------------------------------------------------------------
# Child workers (module-level: picklable under spawn)
# ---------------------------------------------------------------------------


def _select_worker(
    state_root: str, matter: str, task: str, snapshot_ref: str,
    outcome_path: str, barrier,
) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from legal_harness.state.matter_store import MatterStore

    result: dict[str, object] = {}
    try:
        store = MatterStore(Path(state_root))
        barrier.wait(timeout=JOIN_TIMEOUT)
        selection = store.select_business_input(
            matter, task, snapshot_ref,
            expected_current_revision=1, established_by="USER",
        )
        result = {"status": "won", "revision": selection["revision"]}
    except Exception as error:  # noqa: BLE001 - outcome record for the parent
        result = {"status": "refused", "error": f"{type(error).__name__}:{error}"}
    Path(outcome_path).write_text(json.dumps(result), encoding="utf-8")


def _commit_worker(
    state_root: str, run_id: str, outcome_path: str, barrier,
) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from legal_harness.finalization import FinalizationService
    from legal_harness.state.matter_store import MatterStore

    result: dict[str, object] = {}
    try:
        store = MatterStore(Path(state_root))
        service = FinalizationService(store)
        barrier.wait(timeout=JOIN_TIMEOUT)
        committed = service.commit_formal(run_id, forbidden_values=FORBIDDEN)
        result = {
            "status": "committed",
            "run_status": store.run(run_id)["status"],
            "output_sha256": committed["final_check"]["output_sha256"],
            "delivery_path": committed["delivery_path"],
        }
    except Exception as error:  # noqa: BLE001 - outcome record for the parent
        result = {"status": "refused", "error": f"{type(error).__name__}:{error}"}
    Path(outcome_path).write_text(json.dumps(result), encoding="utf-8")


def _crash_after_rename_worker(state_root: str, run_id: str, outcome_path: str) -> None:
    """Controlled crash point: rename the staging file to the delivery target,
    then exit the process hard — no cleanup, no terminal commit."""
    sys.path.insert(0, str(ROOT / "src"))
    from legal_harness.finalization import FinalizationService
    from legal_harness.state.matter_store import MatterStore

    store = MatterStore(Path(state_root))
    service = FinalizationService(store)
    preparation, staging, _manifest, target, _recovery = service._load_preparation(run_id)
    # commit_formal normally creates the delivery directory around its own
    # rename; the crash point sits between rename and terminal commit.
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging, target)
    Path(outcome_path).write_text(
        json.dumps({"status": "renamed_then_crashed", "target": str(target)}),
        encoding="utf-8",
    )
    os._exit(70)  # deliberate hard crash (H-06 controlled crash point)


def _run_outcomes(paths: list) -> list:
    return [json.loads(Path(path).read_text(encoding="utf-8")) for path in paths]


class SelectionRaceTests(unittest.TestCase):
    """Two processes, one matter/task, the same base revision (1)."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state_root = self.root / "state"
        from legal_harness.state.matter_store import MatterStore

        store = MatterStore(self.state_root)
        store.create_matter("matter-race", "cas://" + "a" * 64)
        first = store.record_business_input_snapshot(
            "matter-race", "task-race", _business_payload(), established_by="USER",
        )
        store.select_business_input(
            "matter-race", "task-race", first["snapshot_ref"],
            expected_current_revision=0, established_by="USER",
        )
        self.snapshot_b = store.record_business_input_snapshot(
            "matter-race", "task-race", _business_payload(threshold="700"),
            established_by="USER",
        )
        self.payload_b_sha256 = self.snapshot_b["payload_sha256"]

    def test_two_processes_one_wins_loser_conflicts_and_retry_serializes(self) -> None:
        context = multiprocessing.get_context("spawn")
        outcome_root = self.root / "selection-outcomes"
        outcome_root.mkdir()
        with _spawn_without_main_fixup():
            outcomes_paths = [
                str(outcome_root / f"select-{index}.json") for index in range(2)
            ]
            barrier = context.Barrier(2)
            processes = [
                context.Process(
                    target=_select_worker,
                    args=(str(self.state_root), "matter-race", "task-race",
                          self.snapshot_b["snapshot_ref"], path, barrier),
                )
                for path in outcomes_paths
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(JOIN_TIMEOUT)
            self.assertEqual([process.exitcode for process in processes], [0, 0])
        outcomes = _run_outcomes(outcomes_paths)
        winners = [o for o in outcomes if o["status"] == "won"]
        losers = [o for o in outcomes if o["status"] == "refused"]
        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(losers), 1, outcomes)
        self.assertEqual(winners[0]["revision"], 2)
        # The loser's refusal is the explainable optimistic-revision conflict.
        self.assertIn("business_selection_revision_conflict", str(losers[0]["error"]))

        from legal_harness.state.matter_store import MatterConflictError, MatterStore

        store = MatterStore(self.state_root)
        current = store.current_business_selection("matter-race", "task-race")
        self.assertEqual(current["revision"], 2)
        self.assertEqual(current["snapshot_ref"], self.snapshot_b["snapshot_ref"])
        # History immutable: both revisions preserved.
        history = store.business_selection_history("matter-race", "task-race")
        self.assertEqual([row["revision"] for row in history], [1, 2])
        # CAS still holds the exact winning snapshot bytes.
        snapshot = store.business_snapshot(self.snapshot_b["snapshot_ref"])
        self.assertEqual(snapshot["payload_sha256"], self.payload_b_sha256)
        # A late writer still holding revision 1 cannot slip in (迟到者不盖
        # 新版本) — and the legitimate retry on the LIVE revision serializes.
        with self.assertRaises(MatterConflictError):
            store.select_business_input(
                "matter-race", "task-race", self.snapshot_b["snapshot_ref"],
                expected_current_revision=1, established_by="USER",
            )
        snapshot_c = store.record_business_input_snapshot(
            "matter-race", "task-race", _business_payload(threshold="600"),
            established_by="USER",
        )
        retried = store.select_business_input(
            "matter-race", "task-race", snapshot_c["snapshot_ref"],
            expected_current_revision=2, established_by="USER",
        )
        self.assertEqual(retried["revision"], 3)


class FormalCommitRaceTests(unittest.TestCase):
    """Two processes commit the SAME prepared formal run."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state_root = self.root / "state"
        from legal_harness.finalization import FinalizationService
        from legal_harness.qc import QCService
        from legal_harness.state.matter_store import MatterStore
        from tests.helpers.runtime_fixture import RuntimeFixture, baseline_request

        self.store = MatterStore(self.state_root)
        self.store.create_matter("matter-h06", "cas://" + "b" * 64)
        self.runtime = RuntimeFixture(self.store)
        request = baseline_request(
            matter_id="matter-h06", task_id="h06-formal", output_type="formal_document",
            objective="H-06 concurrency", matter_profile_ref="cas://" + "b" * 64,
            materials_manifest_ref=None,
        )
        request["document_contract_ref"] = self.runtime.document_contract_ref()
        run = self.runtime.start(request)
        self.run_id = run["run_id"]
        content = json.dumps({
            "正文": {"kind": "paragraphs", "items": ["并发定稿唯一段落"], "style_id": "Normal"},
        }, ensure_ascii=False).encode("utf-8")
        self.artifact = f"cas://{self.store.cas.put_bytes(content)['sha256']}"

        def make_result(node: dict, _: bool) -> dict:
            return {
                "schema_version": "1.0", "node_id": node["node_id"], "role_id": node["role_id"],
                "role_contract_hash": node["role_contract_hash"],
                "artifacts": [self.artifact[6:]], "claims": [],
                "payload": {"issues": [], "defects": [], "proposed_tasks": [], "notes": []},
                "open_gaps": [],
            }

        self.runtime.complete_graph(self.run_id, make_result)
        self.store.advance_round(self.run_id)
        qc = QCService(self.store)
        self.qc_refs = [
            f"qc://{qc.evaluate(self.run_id, plane, [self.artifact])['receipt_id']}"
            for plane in qc.required_planes("formal_document")
        ]
        self.service = FinalizationService(self.store)
        prepared = self.service.prepare_formal(
            self.run_id, "complaint", "h06-race.docx", self.artifact,
            qc_receipt_refs=self.qc_refs, forbidden_values=FORBIDDEN,
        )
        self.staging = Path(prepared["staging_path"])
        self.manifest_path = self.staging.parent / "preparation.json"
        self.target = self.store.state_root / "deliveries" / self.run_id / "h06-race.docx"
        self.preparation = json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def _assert_terminal_consistency(self) -> None:
        from legal_harness.state.matter_store import MatterStore

        store = MatterStore(self.state_root)
        self.assertEqual(store.run(self.run_id)["status"], "TERMINAL")
        with closing(store._connect()) as connection:  # white-box consistency check
            terminal_rows = connection.execute(
                "SELECT COUNT(*) FROM terminal_results WHERE run_id=?", (self.run_id,),
            ).fetchone()[0]
        self.assertEqual(terminal_rows, 1)
        self.assertTrue(self.target.is_file())
        file_digest = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.assertEqual(file_digest, self.preparation["output_sha256"])
        # CAS and the terminal result agree with the delivered bytes.
        store.cas.verify(self.preparation["output_sha256"])
        terminal = store.terminal_result(self.run_id)
        self.assertIn(
            f"cas://{self.preparation['output_sha256']}",
            terminal["terminal_result"]["output_artifact_refs"],
        )
        # No half-moved residue: staging gone, no leftover temporary files.
        self.assertFalse(self.staging.exists())
        leftovers = [
            child.name for child in self.staging.parent.iterdir()
            if child.name.startswith(".") and child.name.endswith(".tmp")
        ]
        self.assertEqual(leftovers, [])

    def test_two_processes_commit_one_terminal_and_consistent_state(self) -> None:
        context = multiprocessing.get_context("spawn")
        outcome_root = self.root / "commit-outcomes"
        outcome_root.mkdir()
        with _spawn_without_main_fixup():
            outcomes_paths = [
                str(outcome_root / f"commit-{index}.json") for index in range(2)
            ]
            barrier = context.Barrier(2)
            processes = [
                context.Process(
                    target=_commit_worker,
                    args=(str(self.state_root), self.run_id, path, barrier),
                )
                for path in outcomes_paths
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(JOIN_TIMEOUT)
            self.assertEqual([process.exitcode for process in processes], [0, 0])
        outcomes = _run_outcomes(outcomes_paths)
        committed = [o for o in outcomes if o["status"] == "committed"]
        refused = [o for o in outcomes if o["status"] == "refused"]
        self.assertEqual(len(committed), 1, outcomes)
        self.assertEqual(len(refused), 1, outcomes)
        # The loser's refusal must be a typed, explainable finalization
        # outcome — never a raw FileNotFoundError crash.
        error = str(refused[0]["error"])
        self.assertNotIn("FileNotFoundError", error)
        self.assertTrue(error.startswith("FinalizationError"), error)
        self.assertEqual(committed[0]["output_sha256"], self.preparation["output_sha256"])
        self._assert_terminal_consistency()

    def test_crash_between_rename_and_commit_recovers(self) -> None:
        context = multiprocessing.get_context("spawn")
        outcome_path = str(self.root / "crash-outcome.json")
        with _spawn_without_main_fixup():
            process = context.Process(
                target=_crash_after_rename_worker,
                args=(str(self.state_root), self.run_id, outcome_path),
            )
            process.start()
            process.join(JOIN_TIMEOUT)
            # The child REALLY died mid-flight after the rename.
            self.assertEqual(process.exitcode, 70)
            crashed = json.loads(Path(outcome_path).read_text(encoding="utf-8"))
            self.assertEqual(crashed["status"], "renamed_then_crashed")
        from legal_harness.state.matter_store import MatterStore

        store = MatterStore(self.state_root)
        self.assertEqual(store.run(self.run_id)["status"], "RUNNING")
        # Recovery: the committed run finalizes from the delivered file.
        result = self.service.commit_formal(self.run_id, forbidden_values=FORBIDDEN)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["final_check"]["status"], "PASS")
        self._assert_terminal_consistency()


if __name__ == "__main__":
    unittest.main()
