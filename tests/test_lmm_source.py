"""Pinned math subject resolution: fixed-ref verification (ROOT07) plus the
H-04 four-state FINAL-contract evidence and the B-01 evidence registry.

The positive cross-repo case runs only when ``LH_MATH_MODELING_ROOT`` points
at a checkout of legal-math-modeling at the pinned commit (CI checks it out
explicitly; locally point it at the working clone). Without it the offline
asset-based and negative checks still run.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.lmm.lmm_source import (  # noqa: E402
    EVIDENCE_MISMATCH,
    EVIDENCE_MISSING,
    EVIDENCE_VERIFIED,
    ENV_ROOT,
    FINAL_DIR_RELATIVE,
    PINNED_ATTEMPT,
    PINNED_COMMIT,
    PINNED_MANIFEST_SHA256,
    PINNED_RUN_ID,
    PINNED_TOOLCHAIN_SHA256,
    PINNED_TREE,
    REGISTERED_EVIDENCE,
    MathSubjectError,
    evidence_asset_path,
    load_final_contracts,
    load_registered_evidence,
    pinned_identity,
    resolve_subject,
    verify_subject,
)


def final_dir(root: Path) -> Path:
    path = root / FINAL_DIR_RELATIVE
    path.mkdir(parents=True, exist_ok=True)
    return path


def completion_payload(**subject_overrides) -> dict[str, object]:
    subject = {
        "commit": PINNED_COMMIT,
        "tree": PINNED_TREE,
        "lean_toolchain_sha256": PINNED_TOOLCHAIN_SHA256,
        "lake_manifest_sha256": PINNED_MANIFEST_SHA256,
        "run_id": PINNED_RUN_ID,
        "attempt": PINNED_ATTEMPT,
    }
    subject.update(subject_overrides)
    return {"schema_version": "1.0", "status": "MATH_BUILD_COMPLETE", "subject": subject}


class TestPinnedConstants(unittest.TestCase):
    def test_constants_are_wellformed(self) -> None:
        import re

        # git object ids are 40 hex chars; file hashes are 64
        for value in (PINNED_COMMIT, PINNED_TREE):
            self.assertTrue(re.fullmatch(r"[0-9a-f]{40}", value))
        for value in (PINNED_TOOLCHAIN_SHA256, PINNED_MANIFEST_SHA256):
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", value))
        identity = pinned_identity()
        self.assertEqual(identity.commit, PINNED_COMMIT)
        self.assertEqual(identity.run_id, "34797682659")
        # fingerprint is stable across calls
        self.assertEqual(identity.fingerprint(), pinned_identity().fingerprint())

    def test_b01_registry_lists_both_same_subject_runs(self) -> None:
        """B-01: the supplementary run is single-listed next to the original;
        the original pinned run is untouched and the semantic subject is not
        re-pinned."""
        runs = [str(entry["run_id"]) for entry in REGISTERED_EVIDENCE]
        self.assertEqual(runs, ["34797682659", "35124268367"])
        original = REGISTERED_EVIDENCE[0]
        self.assertEqual(original["role"], "original_pinned_evidence")
        supplementary = REGISTERED_EVIDENCE[1]
        self.assertEqual(supplementary["role"], "supplementary_same_subject")
        self.assertEqual(
            supplementary["artifact"]["zip_sha256"],
            "d6b571a8a538ed9f6b03813b107bab3d44b62a0a81c3a62cffe9486ac745e3cf",
        )
        # Both evidence entries answer to the SAME semantic subject tuple.
        self.assertEqual(pinned_identity().run_id, PINNED_RUN_ID)


class TestEvidenceAsset(unittest.TestCase):
    def test_shipped_asset_validates_against_pinned_constants(self) -> None:
        payload = load_registered_evidence()
        self.assertEqual(payload["schema_version"], "math-subject-evidence/2")
        self.assertTrue(evidence_asset_path().is_file())
        by_run = {entry["run_id"]: entry for entry in payload["registered_evidence"]}
        self.assertIn("34797682659", by_run)
        self.assertIn("35124268367", by_run)
        self.assertEqual(
            by_run["35124268367"]["artifact"]["zip_sha256"],
            REGISTERED_EVIDENCE[1]["artifact"]["zip_sha256"],
        )

    def test_asset_missing_or_drifted_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(MathSubjectError):
                load_registered_evidence(Path(tmp) / "no-such-asset.json")
            drifted = Path(tmp) / "drifted.json"
            payload = json.loads(evidence_asset_path().read_text(encoding="utf-8"))
            payload["semantic_subject"]["commit"] = "f" * 40
            drifted.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(MathSubjectError, "subject_mismatch"):
                load_registered_evidence(drifted)
            payload = json.loads(evidence_asset_path().read_text(encoding="utf-8"))
            payload["registered_evidence"] = [
                entry for entry in payload["registered_evidence"]
                if entry["run_id"] != "35124268367"
            ]
            drifted.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(MathSubjectError, "run_missing"):
                load_registered_evidence(drifted)

    def test_offline_resolution_uses_asset_honestly(self) -> None:
        """H-04: without env root and cache root, resolution works offline via
        the shipped asset — pinned identity, honest basis, NO FINAL-contract
        guarantee granted."""
        env = os.environ.pop(ENV_ROOT, None)
        try:
            subject = resolve_subject(cache_root=None)
        finally:
            if env is not None:
                os.environ[ENV_ROOT] = env
        self.assertEqual(subject.verification_basis, "local_evidence_asset")
        self.assertIsNone(subject.root)
        self.assertEqual(subject.identity.commit, PINNED_COMMIT)
        # Honest: the asset does not grant the local FINAL-contract layer.
        self.assertEqual(subject.contract_evidence_status, EVIDENCE_MISSING)
        self.assertEqual(subject.contract_fingerprints, {})
        self.assertEqual(
            [str(entry["run_id"]) for entry in subject.registered_evidence],
            ["34797682659", "35124268367"],
        )


class TestFinalContractStates(unittest.TestCase):
    """H-04: missing / mismatch / verified are distinct states with distinct
    caller obligations."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_no_files_is_evidence_missing(self) -> None:
        evidence = load_final_contracts(self.root)
        self.assertEqual(evidence.status, EVIDENCE_MISSING)
        self.assertEqual(evidence.fingerprints, {})
        # Missing evidence grants no guarantee but is not inconsistent.
        self.assertTrue(evidence.consistent)

    def test_wrong_subject_is_evidence_mismatch(self) -> None:
        final_dir(self.root).joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(completion_payload(commit="f" * 40)), encoding="utf-8"
        )
        evidence = load_final_contracts(self.root)
        self.assertEqual(evidence.status, EVIDENCE_MISMATCH)
        self.assertFalse(evidence.consistent)
        self.assertEqual(
            evidence.per_file["MATH_COMPLETION.json"]["state"],
            "subject_or_evidence_mismatch",
        )

    def test_wrong_status_is_evidence_mismatch(self) -> None:
        payload = completion_payload()
        payload["status"] = "SOMETHING_ELSE"
        final_dir(self.root).joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
        self.assertEqual(load_final_contracts(self.root).status, EVIDENCE_MISMATCH)

    def test_unregistered_run_or_attempt_is_evidence_mismatch(self) -> None:
        final_dir(self.root).joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(completion_payload(run_id="99999999999")), encoding="utf-8"
        )
        self.assertEqual(load_final_contracts(self.root).status, EVIDENCE_MISMATCH)
        final_dir(self.root).joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(completion_payload(attempt="2")), encoding="utf-8"
        )
        self.assertEqual(load_final_contracts(self.root).status, EVIDENCE_MISMATCH)

    def test_supplementary_b01_run_subject_is_verified(self) -> None:
        """A same-subject FINAL file from the supplementary B-01 run is
        VERIFIED evidence — the registry, not a single constant, defines the
        admissible evidence set."""
        final_dir(self.root).joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(completion_payload(run_id="35124268367")), encoding="utf-8"
        )
        evidence = load_final_contracts(self.root)
        self.assertEqual(evidence.status, EVIDENCE_VERIFIED)
        self.assertEqual(
            evidence.per_file["MATH_COMPLETION.json"]["evidence_run_id"],
            "35124268367",
        )

    def test_all_present_and_consistent_is_evidence_verified(self) -> None:
        directory = final_dir(self.root)
        directory.joinpath("MATH_COMPLETION.json").write_text(
            json.dumps(completion_payload()), encoding="utf-8"
        )
        export = {
            "schema_version": "1.0",
            "status": "READY_FOR_LATER_INTEGRATION_DESIGN",
            "mathematics": {"subject": completion_payload()["subject"]},
        }
        directory.joinpath("EXPORT_CONTRACT.json").write_text(
            json.dumps(export), encoding="utf-8"
        )
        evidence = load_final_contracts(self.root)
        self.assertEqual(evidence.status, EVIDENCE_VERIFIED)
        self.assertTrue(evidence.consistent)
        self.assertEqual(
            set(evidence.fingerprints), {"MATH_COMPLETION.json", "EXPORT_CONTRACT.json"}
        )


class TestSubjectVerification(unittest.TestCase):
    def test_mismatched_checkout_refused(self) -> None:
        """A checkout whose HEAD is not the pinned commit is a hard error —
        use this repository itself as the non-matching checkout."""
        with self.assertRaises(MathSubjectError) as ctx:
            verify_subject(ROOT)
        self.assertIn("math_commit_mismatch", str(ctx.exception))

    def test_missing_root_refused(self) -> None:
        with self.assertRaises(MathSubjectError):
            verify_subject(ROOT / "definitely-not-a-checkout")


@unittest.skipUnless(
    os.environ.get(ENV_ROOT, "").strip(),
    f"real cross-repo verification needs {ENV_ROOT} at commit {PINNED_COMMIT[:12]}",
)
class TestRealCrossRepoSubject(unittest.TestCase):
    def test_pinned_subject_verifies(self) -> None:
        subject = resolve_subject()
        self.assertEqual(subject.identity.commit, PINNED_COMMIT)
        self.assertEqual(subject.identity.tree, PINNED_TREE)
        self.assertEqual(subject.identity.run_id, "34797682659")
        self.assertEqual(subject.identity.fingerprint(), pinned_identity().fingerprint())
        # H-04: verification binds the FIXED SOURCE (HEAD blobs) and records
        # the worktree state instead of trusting on-disk bytes silently
        # (immune to autocrlf checkouts).
        self.assertEqual(subject.verification_basis, "checkout_blob_verified")
        self.assertTrue(subject.root is not None)
        for record in subject.worktree.values():
            self.assertEqual(len(record["blob_sha256"]), 64)
        # When the local checkout carries the FINAL contract files their
        # subject block must agree with the pinned constants.
        if subject.contract_fingerprints:
            self.assertTrue(subject.contract_subject_consistent)


if __name__ == "__main__":
    unittest.main()
