from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
import warnings
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/acceptance"))
sys.path.insert(0, str(ROOT / "tools/activation"))
from acceptance_runner import (  # noqa: E402
    BUSINESSES,
    AcceptanceError,
    _load_protected_verification_keys,
    canonical,
    run_local_acceptance,
    scan_package,
    sha256,
    sign_owner_receipt,
)
from activation_controller import (  # noqa: E402
    assess_gate_reports,
    gate_registry,
    signed_gate_report,
)


class S9AcceptanceTests(unittest.TestCase):
    release = "c" * 64

    def package(self, path: Path, member: str = "plugin.json", raw: bytes = b"{}\n") -> Path:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(member, raw)
        return path

    @staticmethod
    def verification_keys() -> dict[str, tuple[str, bytes]]:
        registry = json.loads((ROOT / "rules/acceptance-inputs.json").read_bytes())
        acceptance_owners = {row["owner"] for row in registry["inputs"]} | {
            "independent_evaluator", "independent_lawyer", "host_owner", "independent_acceptance",
        }
        owners = set(gate_registry().values()) | acceptance_owners
        return {
            owner: (
                f"{owner}-key-v1",
                hashlib.sha256(f"s9-owner-key:{owner}".encode()).digest(),
            )
            for owner in owners
        }

    @staticmethod
    def signed_receipt(
        payload: dict[str, object], owner: str, keys: dict[str, tuple[str, bytes]],
    ) -> dict[str, object]:
        key_id, key = keys[owner]
        unsigned = {**payload, "owner": owner, "owner_key_id": key_id}
        return {**unsigned, "owner_signature": sign_owner_receipt(unsigned, key)}

    def complete_evidence(
        self, root: Path, package: Path, keys: dict[str, tuple[str, bytes]],
    ) -> tuple[Path, Path, dict[str, object]]:
        reports = root / "gate-reports"
        reports.mkdir()
        owners = gate_registry()
        for phase in ("PRE", "LIVE"):
            for gate_id, owner in owners.items():
                key_id, key = keys[owner]
                report = signed_gate_report(
                    gate_id, phase, self.release, ["e" * 64], owner, key_id, key,
                )
                (reports / f"{phase}-{gate_id}.json").write_bytes(canonical(report))
        gate_hashes = assess_gate_reports(
            reports, self.release, {owner: keys[owner] for owner in set(owners.values())},
        )["validated_report_hashes"]
        package_hash = sha256(package.read_bytes())
        evaluated_at = datetime.now(timezone.utc).isoformat()
        input_registry = json.loads((ROOT / "rules/acceptance-inputs.json").read_bytes())["inputs"]
        inputs = []
        for row in input_registry:
            evidence_hashes = gate_hashes if row["id"] == "signed_PRE_LIVE_reports" else [
                hashlib.sha256(f"input:{row['id']}".encode()).hexdigest(),
            ]
            inputs.append(self.signed_receipt({
                "input_id": row["id"], "release_envelope_hash": self.release,
                "package_sha256": package_hash, "evidence_hashes": evidence_hashes,
                "status": "PASS", "evaluated_at": evaluated_at,
            }, row["owner"], keys))
        coverage = [
            self.signed_receipt({
                "business": business, "release_envelope_hash": self.release,
                "package_sha256": package_hash,
                "runtime_manifest_hash": hashlib.sha256(f"runtime:{business}".encode()).hexdigest(),
                "gold_manifest_hash": hashlib.sha256(f"gold:{business}".encode()).hexdigest(),
                "blind_review_hash": hashlib.sha256(f"blind:{business}".encode()).hexdigest(),
                "status": "PASS", "evaluated_at": evaluated_at,
            }, "independent_evaluator", keys)
            for business in BUSINESSES
        ]
        performance = self.signed_receipt({
            "release_envelope_hash": self.release, "package_sha256": package_hash,
            "p95_latency_ms": 50, "maximum_p95_latency_ms": 100, "sample_count": 5,
            "evidence_hashes": [hashlib.sha256(b"host-performance").hexdigest()],
            "status": "PASS", "evaluated_at": evaluated_at,
        }, "host_owner", keys)
        cost = self.signed_receipt({
            "release_envelope_hash": self.release, "package_sha256": package_hash,
            "total_cost_minor": 100, "maximum_cost_minor": 200, "sample_count": 5,
            "evidence_hashes": [hashlib.sha256(b"model-cost").hexdigest()],
            "status": "PASS", "evaluated_at": evaluated_at,
        }, "independent_acceptance", keys)
        review = self.signed_receipt({
            "reviewer_id": "independent-lawyer-01", "release_envelope_hash": self.release,
            "package_sha256": package_hash, "decision": "PASS",
            "evidence_hashes": [hashlib.sha256(b"blind-review").hexdigest()],
            "evaluated_at": evaluated_at,
        }, "independent_lawyer", keys)
        evidence: dict[str, object] = {
            "schema_version": "1.0", "release_envelope_hash": self.release,
            "package_sha256": package_hash, "gate_report_hashes": gate_hashes,
            "inputs": inputs, "business_coverage": coverage,
            "target_host_performance": performance, "model_cost": cost,
            "independent_review": review,
        }
        path = root / "acceptance-evidence.json"
        path.write_bytes(canonical(evidence))
        return path, reports, evidence

    def run_complete(
        self, package: Path, output: Path, evidence: Path, reports: Path,
        keys: dict[str, tuple[str, bytes]], release: str | None = None,
    ) -> dict[str, object]:
        return run_local_acceptance(
            package, output, release or self.release, evidence,
            gate_reports_root=reports, verification_keys=keys,
        )

    def test_default_snapshot_remains_closed_but_complete_external_evidence_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = self.package(root / "package.zip")
            blocked = run_local_acceptance(package, root / "blocked-report", self.release)
            self.assertEqual(blocked["status"], "CLOSED_BLOCK")
            self.assertFalse(blocked["releaseable"])
            self.assertEqual(blocked["local_checks"]["security_contracts"]["status"], "CLOSED_BLOCK")
            self.assertEqual([row["business"] for row in blocked["business_coverage"]], BUSINESSES)
            keys = self.verification_keys()
            evidence_path, reports, _ = self.complete_evidence(root, package, keys)
            passed = self.run_complete(package, root / "pass-report", evidence_path, reports, keys)
            self.assertEqual(passed["status"], "PASS")
            self.assertTrue(passed["releaseable"])
            self.assertEqual(len(passed["gate_report_hashes"]), 44)
            self.assertEqual(
                passed["local_checks"]["security_contracts"],
                {
                    "status": "PASS",
                    "source": "verified_PRE_LIVE_gate_reports",
                    "evidence_hashes": passed["gate_report_hashes"],
                },
            )
            self.assertEqual(len(passed["business_coverage"]), 5)
            self.assertEqual(passed["independent_acceptance"], "PASS")

    def test_tamper_wrong_release_missing_item_and_gate_report_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = self.package(root / "package.zip")
            keys = self.verification_keys()
            evidence_path, reports, evidence = self.complete_evidence(root, package, keys)

            tampered = json.loads(canonical(evidence))
            tampered["inputs"][0]["evidence_hashes"] = ["a" * 64]
            evidence_path.write_bytes(canonical(tampered))
            with self.assertRaisesRegex(AcceptanceError, "owner signature invalid"):
                self.run_complete(package, root / "tamper-report", evidence_path, reports, keys)

            wrong_release = json.loads(canonical(evidence))
            wrong_release["release_envelope_hash"] = "b" * 64
            evidence_path.write_bytes(canonical(wrong_release))
            with self.assertRaisesRegex(AcceptanceError, "top-level binding mismatch"):
                self.run_complete(package, root / "wrong-release-report", evidence_path, reports, keys)

            missing = json.loads(canonical(evidence))
            missing["business_coverage"].pop()
            evidence_path.write_bytes(canonical(missing))
            with self.assertRaisesRegex(AcceptanceError, "contract invalid"):
                self.run_complete(package, root / "missing-report", evidence_path, reports, keys)

            evidence_path.write_bytes(canonical(evidence))
            future_path = reports / "LIVE-G9.json"
            original_gate = future_path.read_bytes()
            owner = gate_registry()["G9"]
            key_id, key = keys[owner]
            now = datetime.now(timezone.utc)
            future_path.write_bytes(canonical(signed_gate_report(
                "G9", "LIVE", self.release, ["e" * 64], owner, key_id, key,
                evaluated_at=now + timedelta(minutes=1),
                expires_at=now + timedelta(minutes=2),
            )))
            with self.assertRaisesRegex(AcceptanceError, "requires all 44"):
                self.run_complete(package, root / "future-gate-report", evidence_path, reports, keys)
            future_path.write_bytes(original_gate)
            (reports / "LIVE-G9.json").unlink()
            with self.assertRaisesRegex(AcceptanceError, "requires all 44"):
                self.run_complete(package, root / "missing-gate-report", evidence_path, reports, keys)

    def test_cross_owner_key_reuse_and_replacement_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = self.package(root / "package.zip")
            keys = self.verification_keys()
            evidence_path, reports, _ = self.complete_evidence(root, package, keys)
            owners = sorted(keys)

            reused = dict(keys)
            reused[owners[1]] = (reused[owners[1]][0], reused[owners[0]][1])
            with self.assertRaisesRegex(AcceptanceError, "independent across owners"):
                self.run_complete(package, root / "reused-key-report", evidence_path, reports, reused)

            replaced = dict(keys)
            replaced[owners[0]], replaced[owners[1]] = replaced[owners[1]], replaced[owners[0]]
            with self.assertRaisesRegex(AcceptanceError, "requires all 44"):
                self.run_complete(package, root / "replaced-key-report", evidence_path, reports, replaced)

    def test_owner_key_registry_must_resolve_inside_protected_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_root = root / "state"
            credentials = state_root / "credentials"
            credentials.mkdir(parents=True)
            keys = self.verification_keys()
            owners: dict[str, dict[str, str]] = {}
            for index, (owner, (key_id, key)) in enumerate(sorted(keys.items())):
                key_path = credentials / f"owner-{index}.key"
                key_path.write_bytes(key)
                owners[owner] = {"key_id": key_id, "key_path": str(key_path)}
            registry_path = credentials / "owner-keys.json"
            registry = {"schema_version": "1.0", "owners": owners}
            registry_path.write_bytes(canonical(registry))
            with patch.dict(os.environ, {"LH_LEGAL_STATE_ROOT": str(state_root)}, clear=False):
                loaded = _load_protected_verification_keys(registry_path)
                self.assertEqual(set(loaded), set(keys))

                outside_key = root / "outside.key"
                outside_key.write_bytes(next(iter(keys.values()))[1])
                tampered = json.loads(canonical(registry))
                tampered["owners"][next(iter(tampered["owners"]))]["key_path"] = str(outside_key)
                registry_path.write_bytes(canonical(tampered))
                with self.assertRaisesRegex(AcceptanceError, "owner key path invalid"):
                    _load_protected_verification_keys(registry_path)

    def test_forbidden_path_identifier_and_evaluator_payload_fail_package_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            forbidden = self.package(root / "forbidden.zip", "tests/secret.txt", b"ok")
            self.assertEqual(scan_package(forbidden)["status"], "FAIL")
            casefolded_forbidden = self.package(
                root / "casefolded-forbidden.zip", "Tests/secret.txt", b"ok",
            )
            self.assertEqual(scan_package(casefolded_forbidden)["status"], "FAIL")
            synthetic_phone = b"138" + b"1234" + b"5679"
            pii = self.package(root / "pii.zip", "plugin.json", synthetic_phone)
            self.assertEqual(scan_package(pii)["status"], "FAIL")
            evaluator = self.package(root / "evaluator.zip", "runtime/evaluator-gold.json", b'{"raw":"answer"}')
            evaluator_scan = scan_package(evaluator)
            self.assertEqual(evaluator_scan["status"], "FAIL")
            self.assertEqual(evaluator_scan["findings"][0]["reason"], "evaluator_payload_forbidden")
            report = run_local_acceptance(evaluator, root / "evaluator-report", self.release)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(report["evaluator_payload_inside_runtime"])
            digest_member = self.package(
                root / "hash.zip", "manifest.json",
                b'{"sha256":"abcdef1381234567912345678901234567890123456789012345678901234567"}',
            )
            self.assertEqual(scan_package(digest_member)["status"], "PASS")

    def test_windows_unsafe_duplicate_and_case_colliding_package_paths_fail(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index, unsafe in enumerate(("C" + ":" + "/x", "CON", "runtime/data:stream")):
                package = self.package(root / f"unsafe-{index}.zip", unsafe, b"unsafe")
                self.assertEqual(scan_package(package)["status"], "FAIL", unsafe)

            collision = root / "collision.zip"
            with zipfile.ZipFile(collision, "w") as archive:
                archive.writestr("plugin.json", b"one")
                archive.writestr("Plugin.json", b"two")
            reasons = {row["reason"] for row in scan_package(collision)["findings"]}
            self.assertIn("case_insensitive_package_path_collision", reasons)

            duplicate = root / "duplicate.zip"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(duplicate, "w") as archive:
                    archive.writestr("plugin.json", b"one")
                    archive.writestr("plugin.json", b"two")
            reasons = {row["reason"] for row in scan_package(duplicate)["findings"]}
            self.assertIn("duplicate_package_path", reasons)


if __name__ == "__main__":
    unittest.main()
