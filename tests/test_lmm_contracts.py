"""ROOT07 contract mirrors: property tests binding the Python mirrors to the
pinned Lean statements of JurisLean.FullMath (legal-math-modeling @
5084f25e69ae27332404dc9f341a61d46ef0fc53).

Each test cites the theorem it mirrors. These tests bind the harness mirror
to the declared contracts by testing (the release's own evidence statement
excludes kernel proof of CPython); they are pure stdlib and offline.
"""

from __future__ import annotations

import sys
import unittest
from fractions import Fraction
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from legal_harness.integrations.lmm.lmm_contracts import (  # noqa: E402
    ASSESSMENT_COMPLETED_UNPROVEN,
    ASSESSMENT_INCOMPLETE,
    CondRuling,
    EvidenceLedger,
    Finding,
    Gate,
    IdentityBoundCache,
    IdentityInvalidated,
    MathIdentity,
    Obs,
    adverse_of,
    cache_hit,
    chain_carries_ids,
    chain_generates_no_court,
    dedup,
    doc_get,
    doc_put,
    doc_put_commutes,
    doc_put_put,
    erase_after_put,
    erase_key,
    erase_key_idempotent,
    is_plain,
    obs_total,
    observer_outside_closure,
    parse_l,
    parse_render_roundtrip,
    policy_is_the_only_domain_input,
    reject_duplicate_key,
    render_l,
    run_chain,
    terminal_effect,
    unique_keys,
)


def _identity(**overrides) -> MathIdentity:
    base = dict(
        commit="5084f25e69ae27332404dc9f341a61d46ef0fc53",
        tree="184a766a2d22b1c4be31bb119e4b82b76f0be540",
        lean_toolchain_sha256="54727eec5cba149c18842e6deb5c41b369d66455c93ce135d7d5347c782b2325",
        lake_manifest_sha256="7230ea7eeaf37899cdf17d1c878e853e3650d276e6ec6b7f1d2f4c841952963e",
        run_id="34797682659",
        attempt="1",
    )
    base.update(overrides)
    return MathIdentity(**base)


class TestB07IdentityCache(unittest.TestCase):
    def test_version_change_invalidates(self) -> None:
        """mirror of version_change_invalidates: any element change misses."""
        same = _identity()
        other = _identity(lean_toolchain_sha256="0" * 64)
        self.assertFalse(cache_hit(same, other))
        self.assertTrue(cache_hit(same, _identity()))
        cache = IdentityBoundCache()
        cache.put(same, "conclusion", {"ok": True})
        self.assertEqual(cache.get(same, "conclusion"), {"ok": True})
        with self.assertRaises(IdentityInvalidated):
            cache.get(other, "conclusion")
        self.assertEqual(cache.invalidations, 1)
        self.assertNotEqual(same.fingerprint(), other.fingerprint())

    def test_cache_hit_only_same_version(self) -> None:
        """mirror of cache_hit_only_same_version: hit implies full equality."""
        hit = _identity(run_id="99999999999")  # run id is NOT part of cacheKey
        self.assertTrue(cache_hit(_identity(), hit))


class TestP04EvidenceIdentity(unittest.TestCase):
    def test_dedup_no_double_update(self) -> None:
        """mirror of dedup_no_double_update: obsTotal(o::o::l)=obsTotal(o::l)."""
        o = Obs.of(5, "3/4")
        rest = [Obs.of(6, "1/2"), Obs.of(7, "1/8")]
        self.assertEqual(obs_total([o, o] + rest), obs_total([o] + rest))

    def test_dedup_conflict_not_overwrite(self) -> None:
        """mirror of dedup_conflict_not_overwrite: first acceptance binds."""
        first, conflict = Obs.of(9, "1/3"), Obs.of(9, "2/3")
        self.assertEqual(
            [o.id for o in dedup([conflict, first])], [o.id for o in dedup([first])]
        )
        ledger = EvidenceLedger()
        ledger.submit(first)
        event = ledger.submit(conflict)
        self.assertEqual(event["outcome"], "CONFLICT_NOT_OVERWRITTEN")
        self.assertEqual(ledger.total(), Fraction(1, 3))

    def test_exclusion_no_langer_top(self) -> None:
        """mirror of exclusion_no_langer_top: exclusion commutes with dedup;
        derived aggregates never depend on excluded ids. Deterministic case
        sweep over id/value/submission-length combinations."""
        for case, (span, length) in enumerate(product((4, 6), (8, 24))):
            submission = [
                Obs((case * 7 + step * 3) % span, Fraction(step * 5, 7))
                for step in range(length)
            ]
            k = (case + 1) % span
            accepted = dedup(submission)
            direct = [o for o in accepted if o.id != k]
            excluded_first = dedup([o for o in submission if o.id != k])
            self.assertEqual([o.id for o in excluded_first], [o.id for o in direct])
            self.assertEqual(
                obs_total(excluded_first), sum((o.value for o in direct), Fraction(0))
            )

    def test_ledger_append_only_and_residue_free(self) -> None:
        ledger = EvidenceLedger()
        ledger.submit(Obs.of(1, "1/2"))
        ledger.submit(Obs.of(2, "1/4"))
        derived = ledger.derived_feature_excluding(1, lambda rows: obs_total(rows))
        self.assertEqual(derived, Fraction(1, 4))
        self.assertEqual(
            ledger.derived_feature_excluding(1, lambda rows: sorted(o.id for o in rows)),
            [2],
        )
        self.assertEqual(len(ledger.events()), 2)


class TestB02ReadinessGate(unittest.TestCase):
    def test_no_terminal_when_incomplete(self) -> None:
        """mirror of no_terminal_when_incomplete / incomplete_no_terminal_effect:
        any false gate ⇒ pending, no terminal effect."""
        for gate in (
            Gate(False, True, True),
            Gate(True, False, True),
            Gate(True, True, False),
            Gate(False, False, False),
        ):
            self.assertFalse(gate.terminal())
            self.assertIsNone(terminal_effect(gate, {"effect": "ruling"}))

    def test_terminal_requires_all_gates(self) -> None:
        self.assertTrue(Gate(True, True, True).terminal())
        effect = terminal_effect(Gate(True, True, True), "ruling")
        self.assertEqual(effect, "ruling")

    def test_unproven_declares_adverse(self) -> None:
        """mirror of unproven_declares_adverse / incomplete_declares_nothing."""
        self.assertEqual(
            adverse_of(ASSESSMENT_COMPLETED_UNPROVEN, "burden_unmet"), "burden_unmet"
        )
        self.assertIsNone(adverse_of(ASSESSMENT_INCOMPLETE, "burden_unmet"))

    def test_opinion_not_judgment(self) -> None:
        """mirror of opinion_not_judgment: constructors never interchangeable."""
        self.assertNotEqual(Finding.lawyer_opinion(3), Finding.court_judgment(3))
        with self.assertRaises(TypeError):
            Finding.lawyer_opinion(3).as_court_judgment()


class TestC05ConditionalIsolation(unittest.TestCase):
    def test_chain_carries_ids_and_no_court(self) -> None:
        """mirror of chain_carries_ids / chain_generates_no_court."""
        rulings = run_chain("policy_x", [1, 2, 3])
        self.assertTrue(chain_carries_ids("policy_x", [1, 2, 3], rulings))
        self.assertTrue(chain_generates_no_court(rulings))
        self.assertTrue(
            all(r == CondRuling.conditional(i, "policy_x") for r, i in zip(rulings, [1, 2, 3]))
        )

    def test_policy_is_the_only_domain_input(self) -> None:
        """mirror of policy_is_the_only_domain_input."""
        with self.assertRaises(AssertionError):
            policy_is_the_only_domain_input("p1", "p1", 1)
        self.assertTrue(policy_is_the_only_domain_input("p1", "p2", 4))
        self.assertNotEqual(CondRuling.conditional(4, "p1"), CondRuling.conditional(4, "p2"))

    def test_engine_cannot_emit_court_act(self) -> None:
        """The engine output space is conditional-only; the courtAct
        constructor is never reachable through runChain."""
        rulings = run_chain("p", list(range(20)))
        self.assertTrue(chain_generates_no_court(rulings))
        act = CondRuling.court_act(5)
        self.assertTrue(all(r != act for r in rulings))


class TestDocumentDeliveryByteGrammar(unittest.TestCase):
    def test_parse_render_roundtrip(self) -> None:
        """mirror of parse_render_roundtrip / root_DOCUMENT_DELIVERY."""
        samples = [
            "",
            "plain ascii",
            "自由中文文本也在受支持语法内",
            "digits 0123 and punctuation ,.;:!?",
        ]
        for sample in samples:
            self.assertTrue(is_plain(sample))
            self.assertTrue(parse_render_roundtrip(sample))
            self.assertEqual(parse_l(render_l(sample)), (sample, ""))
        self.assertEqual(render_l("x"), '"x"')

    def test_out_of_grammar_rejected(self) -> None:
        for sample in ['has "quote"', "back\\slash", '"mixed']:
            self.assertFalse(is_plain(sample))
        self.assertIsNone(parse_l("no opening quote"))
        self.assertIsNone(parse_l('\\escape"'))
        self.assertIsNone(parse_l('"unterminated'))
        self.assertIsNone(parse_l(""))

    def test_lens_laws(self) -> None:
        """mirror of docGet_put / docPut_docPut / eraseKey_idem /
        eraseKey_docPut and put/put map-level commutation."""
        base = (("a", "1"), ("b", "2"))
        self.assertEqual(doc_get(doc_put(base, "a", "9"), "a"), "9")
        self.assertTrue(doc_put_put(base, "a", "old", "new"))
        self.assertTrue(erase_key_idempotent(base, "a"))
        self.assertTrue(erase_after_put(base, "a", "3"))
        self.assertTrue(doc_put_commutes(base, "a", "x", "b", "y"))
        self.assertTrue(doc_put_commutes(base, "c", "x", "a", "y"))
        self.assertTrue(unique_keys(base))
        self.assertFalse(unique_keys((("a", "1"), ("a", "2"))))

    def test_observer_outside_closure(self) -> None:
        """mirror of observer_outside_closure: an observer independent of the
        key sees no effect of putting it."""
        def observer(document) -> str:
            return "|".join(v for k, v in document if k != "secret")

        base = (("public", "p"),)
        self.assertTrue(observer_outside_closure(observer, base, "secret", "s"))
        dependent = lambda document: str(doc_get(document, "secret"))  # noqa: E731
        self.assertFalse(observer_outside_closure(dependent, base, "secret", "s"))

    def test_unique_keys_reject_duplicate(self) -> None:
        """mirror of unique_keys_reject_duplicate."""
        with self.assertRaises(ValueError):
            reject_duplicate_key((("k", "v"),), "k", "w")
        reject_duplicate_key((("k", "v"),), "other", "w")


if __name__ == "__main__":
    unittest.main()
