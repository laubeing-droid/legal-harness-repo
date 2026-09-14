"""Pinned math subject resolution: fixed-ref verification (ROOT07).

The positive cross-repo case runs only when ``LH_MATH_MODELING_ROOT`` points
at a checkout of legal-math-modeling at the pinned commit (CI checks it out
explicitly; locally point it at the working clone). Without it the negative
and constant checks still run offline.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.lmm.lmm_source import (  # noqa: E402
    ENV_ROOT,
    PINNED_COMMIT,
    PINNED_MANIFEST_SHA256,
    PINNED_TOOLCHAIN_SHA256,
    PINNED_TREE,
    MathSubjectError,
    pinned_identity,
    resolve_subject,
    verify_subject,
)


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

    def test_resolve_without_subject_skips_cleanly(self) -> None:
        env = os.environ.pop(ENV_ROOT, None)
        try:
            with self.assertRaises(MathSubjectError):
                resolve_subject(cache_root=None)
        finally:
            if env is not None:
                os.environ[ENV_ROOT] = env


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
        # When the local checkout carries the FINAL contract files their
        # subject block must agree with the pinned constants.
        if subject.contract_fingerprints:
            self.assertTrue(subject.contract_subject_consistent)


if __name__ == "__main__":
    unittest.main()
