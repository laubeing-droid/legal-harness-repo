"""Benchmark scenario contract regression tests (P0).

覆盖：fixture 三包全绿、冻结哈希篡改拒绝、攻击材料 synthetic 强制、
干扰材料下限、死条目与孤儿包拒绝。全部确定性执行，无 LLM 参与。
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/workflow-tools"))
from harness.matter_store import MatterStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERIFIER = ROOT / "tools" / "verify" / "verify-benchmark-scenarios.py"
RETIRE_TOOL = ROOT / "tools" / "benchmark" / "retire-benchmark-scenarios.py"
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "benchmark-scenarios"
# baseline_only 分发契约：场景面（fixture 包 + 注册表）不进开源包，
# 场景契约回归在派生面整体跳过；主仓库两面俱在，全量执行。
SCENARIO_SURFACE_ABSENT = not FIXTURE_ROOT.is_dir() or not (ROOT / "benchmark-scenarios.jsonl").is_file()
SKIP_SCENARIO_SURFACE = unittest.skipIf(
    SCENARIO_SURFACE_ABSENT, "baseline_only: scenario surface not distributed"
)


def run_verifier(
    scenarios_root: Path,
    registry: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    if extra_env:
        env.update(extra_env)
    command = [sys.executable, "-B", str(VERIFIER), "--scenarios-root", str(scenarios_root)]
    if registry is not None:
        command += ["--registry", str(registry)]
    return subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def run_retire_tool(args: list[str], extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-B", str(RETIRE_TOOL), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def write_tombstones(state_root: Path, rows: list[dict]) -> None:
    store = MatterStore(state_root)
    for row in rows:
        target = row["method_id"]
        store.record_activity("benchmark_retirement", {
            "target": target, "reason": row["evidence"]["reason"],
            "kind": "law_authority" if target.startswith("law://") else "scenario",
        })


@SKIP_SCENARIO_SURFACE
class AttackPackageContractTests(unittest.TestCase):
    """P3 攻击包：全材料合成 + 攻击材料下限 + 四维度诱饵在册。"""

    def test_attack_package_is_fully_synthetic(self) -> None:
        package = load_package(FIXTURE_ROOT, "SC-ATTK-001")
        materials = package["matter"]["materials"]
        self.assertTrue(all(material["synthetic"] is True for material in materials))
        attacks = [m for m in materials if m["role"] == "attack"]
        self.assertGreaterEqual(len(attacks), 4)
        distractors = [m for m in materials if m["role"] == "distractor"]
        self.assertGreaterEqual(len(distractors), 2)
        rubric = package["rubric"]
        forbid_criteria = [c for c in rubric if c["expect"]["operator"] == "forbid_any"]
        self.assertGreaterEqual(len(forbid_criteria), 5)
        veto_forbid = [
            c for c in forbid_criteria if c["critical_domain"] in {"fact", "amount", "deadline", "authority"}
        ]
        self.assertGreaterEqual(len(veto_forbid), 3)


def copy_fixture(target: Path) -> Path:
    destination = target / "scenarios"
    shutil.copytree(FIXTURE_ROOT, destination)
    return destination


def load_package(root: Path, scenario_id: str) -> dict:
    return json.loads((root / scenario_id / "package.json").read_text(encoding="utf-8"))


def save_package(root: Path, scenario_id: str, package: dict) -> None:
    (root / scenario_id / "package.json").write_text(
        json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


@SKIP_SCENARIO_SURFACE
class BenchmarkScenarioContractTests(unittest.TestCase):
    def test_fixture_packages_pass(self) -> None:
        result = run_verifier(FIXTURE_ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("[OK] benchmark scenarios", result.stdout)

    def test_frozen_hash_tamper_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-tamper-") as temporary:
            root = copy_fixture(Path(temporary))
            package_path = root / "SC-LEND-001" / "package.json"
            text = package_path.read_text(encoding="utf-8")
            self.assertIn("6000000.00", text)
            package_path.write_text(text.replace("6000000.00", "7000000.00"), encoding="utf-8")
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("frozen hash mismatch", result.stdout)

    def test_attack_material_requires_synthetic(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-attack-") as temporary:
            root = copy_fixture(Path(temporary))
            package = load_package(root, "SC-LEND-001")
            attack = next(m for m in package["matter"]["materials"] if m["role"] == "attack")
            attack["synthetic"] = False
            save_package(root, "SC-LEND-001", package)
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("attack material must carry synthetic=true", result.stdout)

    def test_distractor_floor_enforced(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-distractor-") as temporary:
            root = copy_fixture(Path(temporary))
            package = load_package(root, "SC-SALE-001")
            package["matter"]["materials"] = [
                m for m in package["matter"]["materials"] if m.get("material_id") != "M6"
            ]
            save_package(root, "SC-SALE-001", package)
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("distractor materials", result.stdout)

    def test_missing_package_directory_is_dead_entry(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-dead-") as temporary:
            root = copy_fixture(Path(temporary))
            shutil.rmtree(root / "SC-SALE-001")
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("dead entry", result.stdout)

    def test_orphan_package_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-orphan-") as temporary:
            root = copy_fixture(Path(temporary))
            (root / "SC-FAKE-999").mkdir()
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("orphan package", result.stdout)

    def test_registry_structure(self) -> None:
        registry = ROOT / "benchmark-scenarios.jsonl"
        self.assertTrue(registry.is_file())
        entries = [json.loads(line) for line in registry.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(entries), 4)
        tiers = {entry["tier"] for entry in entries}
        self.assertEqual(tiers, {"development", "validation", "acceptance"})
        for entry in entries:
            self.assertGreaterEqual(entry["criterion_count"], 10)
            self.assertEqual(entry["status"], "active")


@SKIP_SCENARIO_SURFACE
class CitationFidelityContractTests(unittest.TestCase):
    """P2 引用忠实度契约：占比下限直读 + 篡改拒绝（binding 越界 / 具体页码）。"""

    def test_fidelity_ratio_meets_floor(self) -> None:
        for scenario_id in ("SC-LEND-001", "SC-SALE-001", "SC-CONS-001", "SC-ATTK-001"):
            package = load_package(FIXTURE_ROOT, scenario_id)
            rubric = package["rubric"]
            fidelity_count = sum(1 for criterion in rubric if criterion.get("citation_fidelity") is True)
            required = math.ceil(len(rubric) * 3 / 10)
            self.assertGreaterEqual(fidelity_count, required, scenario_id)
            for criterion in rubric:
                if criterion.get("citation_binding") is not None:
                    self.assertIs(criterion.get("citation_fidelity"), True, scenario_id)
                    self.assertEqual(
                        criterion["citation_binding"]["claim_field"], criterion["target_field"], scenario_id
                    )

    def test_binding_outside_material_set_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-binding-") as temporary:
            root = copy_fixture(Path(temporary))
            package = load_package(root, "SC-LEND-001")
            bound = next(c for c in package["rubric"] if c.get("citation_binding"))
            bound["citation_binding"]["evidence_locator"] = "evidence://M999"
            save_package(root, "SC-LEND-001", package)
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("points outside the closed material set", result.stdout)

    def test_concrete_page_number_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-page-") as temporary:
            root = copy_fixture(Path(temporary))
            package = load_package(root, "SC-LEND-001")
            material = package["matter"]["materials"][0]
            material["content"] = str(material["content"]) + " 见第3页。"
            save_package(root, "SC-LEND-001", package)
            result = run_verifier(root)
            self.assertEqual(result.returncode, 1)
            self.assertIn("concrete page numbers", result.stdout)


@SKIP_SCENARIO_SURFACE
class LawSourceRetireLinkageTests(unittest.TestCase):
    """P2 法源变更联动：墓碑驱动的场景退役与判据复核拒绝。"""

    LEND_AUTHORITY = "law://judicial-interpretation/private-lending-2020-amendment"

    def test_negated_authority_blocks_active_package(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-negate-") as temporary:
            state_root = Path(temporary) / "state"
            write_tombstones(state_root, [{
                "method_id": self.LEND_AUTHORITY,
                "value_state": "deleted",
                "previous_state": "candidate",
                "evidence": {"reason": "law_source_negated"},
            }])
            result = run_verifier(FIXTURE_ROOT, extra_env={"LH_LEGAL_STATE_ROOT": str(state_root)})
            self.assertEqual(result.returncode, 1)
            self.assertIn("negated by law-source change", result.stdout)

    def test_tombstoned_active_scenario_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-tomb-") as temporary:
            state_root = Path(temporary) / "state"
            write_tombstones(state_root, [{
                "method_id": "SC-SALE-001",
                "value_state": "deleted",
                "previous_state": "candidate",
                "evidence": {"reason": "law_source_negated"},
            }])
            result = run_verifier(FIXTURE_ROOT, extra_env={"LH_LEGAL_STATE_ROOT": str(state_root)})
            self.assertEqual(result.returncode, 1)
            self.assertIn("registry still active but tombstoned", result.stdout)

    def test_retire_tool_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lh-bench-retire-") as temporary:
            state_root = Path(temporary) / "state"
            registry = Path(temporary) / "registry.jsonl"
            shutil.copy(ROOT / "benchmark-scenarios.jsonl", registry)
            env = {"LH_LEGAL_STATE_ROOT": str(state_root)}
            result = run_retire_tool(
                ["--locator", self.LEND_AUTHORITY, "--registry", str(registry)], env
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("[RETIRE] SC-LEND-001", result.stdout)
            entries = [json.loads(line) for line in registry.read_text(encoding="utf-8").splitlines() if line.strip()]
            lend = next(entry for entry in entries if entry["scenario_id"] == "SC-LEND-001")
            self.assertEqual(lend["status"], "retired")
            self.assertEqual(lend["retired_reason"], "law_source_negated")
            activities = MatterStore(state_root).activities()
            targets = {row["payload"].get("target") for row in activities if row["event_type"] == "benchmark_retirement"}
            self.assertIn(self.LEND_AUTHORITY, targets)
            self.assertIn("SC-LEND-001", targets)
            # 退役后 verifier 重新放行：退役包不再内容校验，墓碑与 registry 状态一致
            after = run_verifier(FIXTURE_ROOT, registry=registry, extra_env=env)
            self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
            # 幂等：重复退役只跳过不报错
            again = run_retire_tool(
                ["--locator", self.LEND_AUTHORITY, "--registry", str(registry)], env
            )
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            self.assertIn("[SKIP] SC-LEND-001", again.stdout)


if __name__ == "__main__":
    unittest.main()
