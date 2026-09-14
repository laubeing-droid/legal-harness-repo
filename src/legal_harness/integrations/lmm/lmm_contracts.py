"""Math-repo contract mirrors for legal-math-modeling integration (ROOT07).

Every definition in this module mirrors, function for function, a declared
Lean definition or theorem of ``JurisLean.FullMath`` at the pinned release
subject (commit ``5084f25e69ae27332404dc9f341a61d46ef0fc53``). Each public
object names the theorem it mirrors in its docstring; the receipt layer
(``lmm_custody``/``lmm_revision``/``lmm_document``) records those names so a
delivery receipt can state exactly which formal statements were exercised.

This is a harness-side implementation of the declared contracts. Per the
release contract's own evidence statement ("Lean kernel proofs of declared
contracts plus current reference tests; not kernel proof of CPython"), passing
the mirrored property tests binds this code to the Lean statements by testing,
not by kernel proof. Nothing here modifies the math repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Callable, Iterable, Sequence

from ...runtime.protocol import canonical_json, sha256_hex

# ---------------------------------------------------------------------------
# Subject identity (EXPORT_CONTRACT.json "mathematics.subject" / B07 carrier)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MathIdentity:
    """The math-repository identity fingerprint carried by every custodied
    artifact: commit + tree + lean toolchain + lake manifest. The release
    contract's subject block makes these the identity of the formal evidence;
    B07's ``cacheKey`` is mirrored as the four-element tuple below so that any
    element change misses the cache (certificates never cross versions)."""

    commit: str
    tree: str
    lean_toolchain_sha256: str
    lake_manifest_sha256: str
    repository: str = "laubeing-droid/legal-math-modeling"
    run_id: str = ""
    attempt: str = ""

    @property
    def cache_key(self) -> tuple[str, str, str, str]:
        # mirror FullMath.Burden cacheKey (full version triple -> full identity)
        return (
            self.commit,
            self.tree,
            self.lean_toolchain_sha256,
            self.lake_manifest_sha256,
        )

    def fingerprint(self) -> str:
        """Stable hash of the identity block for receipts and evidence JSON."""
        return sha256_hex(
            canonical_json(
                {
                    "repository": self.repository,
                    "commit": self.commit,
                    "tree": self.tree,
                    "lean_toolchain_sha256": self.lean_toolchain_sha256,
                    "lake_manifest_sha256": self.lake_manifest_sha256,
                    "run_id": self.run_id,
                    "attempt": self.attempt,
                }
            )
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "repository": self.repository,
            "commit": self.commit,
            "tree": self.tree,
            "lean_toolchain_sha256": self.lean_toolchain_sha256,
            "lake_manifest_sha256": self.lake_manifest_sha256,
            "run_id": self.run_id,
            "attempt": self.attempt,
            "fingerprint": self.fingerprint(),
        }


def cache_hit(stored: MathIdentity, current: MathIdentity) -> bool:
    """mirror of ``FullMath.Burden.cacheHit`` /
    ``version_change_invalidates``: a different identity never hits."""
    return stored.cache_key == current.cache_key


class IdentityInvalidated(KeyError):
    """mirror of B07(c): a cached conclusion was consulted under a changed
    math identity. Never serves the stale entry."""

    def __init__(self, stored: MathIdentity, current: MathIdentity) -> None:
        super().__init__(
            f"math_identity_changed:{stored.fingerprint()[:16]}->{current.fingerprint()[:16]}"
        )
        self.stored = stored
        self.current = current


class IdentityBoundCache:
    """mirror of B07(c) ``cache_hit_only_same_version``: the cache is bound to
    one math identity at a time. Entries are keyed by the full identity; a
    consultation under a different identity raises IdentityInvalidated —
    certificates never cross versions, and the stale entry is never served."""

    def __init__(self) -> None:
        self._entries: dict[tuple[tuple[str, str, str, str], str], object] = {}
        self._bound: MathIdentity | None = None
        self._invalidations = 0

    def bind(self, identity: MathIdentity) -> None:
        if self._bound is not None and not cache_hit(self._bound, identity):
            self._invalidations += 1
            stale, self._entries = self._bound, {}
        else:
            stale = None
        self._bound = identity
        if stale is not None:
            raise IdentityInvalidated(stale, identity)

    def put(self, identity: MathIdentity, key: str, value: object) -> None:
        # Binding through put is silent: filling the cache under a new
        # subject is normal operation; only *consulting* across versions is
        # refused. On a real identity change the old entries are dropped.
        if self._bound is not None and not cache_hit(self._bound, identity):
            self._invalidations += 1
            self._entries = {}
        self._bound = identity
        self._entries[(identity.cache_key, key)] = value

    def get(self, identity: MathIdentity, key: str) -> object:
        if self._bound is not None and not cache_hit(self._bound, identity):
            self._invalidations += 1
            raise IdentityInvalidated(self._bound, identity)
        if (identity.cache_key, key) not in self._entries:
            raise KeyError(f"cache_miss:{key}")
        return self._entries[(identity.cache_key, key)]

    @property
    def invalidations(self) -> int:
        return self._invalidations


# ---------------------------------------------------------------------------
# P04 — observation identity (Probability/EvidenceIdentity.lean)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Obs:
    """mirror of ``FullMath.Probability.Obs``: an observation with explicit
    identity. Values are exact rationals (never floats)."""

    id: int
    value: Fraction

    @staticmethod
    def of(obs_id: int, value: Fraction | int | str) -> "Obs":
        return Obs(obs_id, Fraction(value))


def dedup(submission: Sequence[Obs]) -> list[Obs]:
    """mirror of ``dedup``/``dedupAux``: first-accepted deduplication by id
    with a Boolean seen-set; order-free acceptance by construction."""
    seen: set[int] = set()
    accepted: list[Obs] = []
    for obs in submission:
        if obs.id in seen:
            continue
        seen.add(obs.id)
        accepted.append(obs)
    return accepted


def obs_total(submission: Sequence[Obs]) -> Fraction:
    """mirror of ``obsTotal``: aggregate over deduplicated observations."""
    return sum((o.value for o in dedup(submission)), Fraction(0))


class DuplicateEvidenceRejected(ValueError):
    """A resubmission or conflicting value under a bound id is recorded as
    rejected and never applied (P04(a)/(b)); the original stays intact."""


class EvidenceLedger:
    """Append-only custody ledger for evidence increments (P04).

    - same id resubmission: recorded, NOT applied twice
      (``dedup_no_double_update``);
    - conflicting value under a bound id: recorded as rejected, the accepted
      value is NOT overwritten (``dedup_conflict_not_overwrite``);
    - exclusion by id commutes with acceptance, so derived aggregates never
      depend on excluded ids (``exclusion_no_langer_top``).
    """

    def __init__(self) -> None:
        self._accepted: list[Obs] = []
        self._seen: set[int] = set()
        self._events: list[dict[str, object]] = []

    def submit(self, obs: Obs) -> dict[str, object]:
        if obs.id in self._seen:
            prior = next(o for o in self._accepted if o.id == obs.id)
            outcome = "DUPLICATE_NOT_APPLIED" if prior.value == obs.value else "CONFLICT_NOT_OVERWRITTEN"
            event = {
                "kind": "evidence_increment",
                "obs_id": obs.id,
                "outcome": outcome,
                "accepted_value": str(prior.value),
                "submitted_value": str(obs.value),
            }
            self._events.append(event)
            return event
        self._seen.add(obs.id)
        self._accepted.append(obs)
        event = {
            "kind": "evidence_increment",
            "obs_id": obs.id,
            "outcome": "ACCEPTED",
            "accepted_value": str(obs.value),
            "submitted_value": str(obs.value),
        }
        self._events.append(event)
        return event

    def accepted(self) -> tuple[Obs, ...]:
        return tuple(self._accepted)

    def total(self) -> Fraction:
        """Aggregate over the accepted set (``obsTotal``)."""
        return obs_total(self._accepted)

    def total_excluding(self, excluded_id: int) -> Fraction:
        """Derived aggregate over the retained set: excluding an id removes
        every trace of it (``exclusion_no_langer_top`` via ``exclP``)."""
        return sum(
            (o.value for o in self._accepted if o.id != excluded_id),
            Fraction(0),
        )

    def derived_feature_excluding(self, excluded_id: int, feature: Callable[[Sequence[Obs]], object]) -> object:
        """Any derived feature computed over the retained set after exclusion.
        The no-residue property is the caller-visible guarantee that this equals
        the same feature computed over a submission history that never
        contained the excluded id."""
        retained = [o for o in dedup(self._accepted) if o.id != excluded_id]
        return feature(retained)

    def events(self) -> tuple[dict[str, object], ...]:
        return tuple(self._events)

    def restore(self, accepted: Sequence[Obs]) -> None:
        """Rebuild an empty ledger's accepted set from persisted state (used
        when a custody ledger is reloaded). Events are not replayed — they
        are historical records, not live increments."""
        self._accepted = list(accepted)
        self._seen = {o.id for o in accepted}


# ---------------------------------------------------------------------------
# B02 — readiness gate and constructor separation (Burden/Readiness.lean)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    """mirror of ``FullMath.Burden.Gate``."""

    stage_ready: bool
    assessment_complete: bool
    authority_valid: bool

    def terminal(self) -> bool:
        # mirror of terminal: all three gates must hold
        return self.stage_ready and self.assessment_complete and self.authority_valid


PENDING = "PENDING"


def terminal_effect(gate: Gate, ruling: object) -> object | None:
    """mirror of ``terminalEffect``: any false gate yields no terminal effect
    at all (``incomplete_no_terminal_effect``); the caller must treat the
    revision as pending."""
    return ruling if gate.terminal() else None


def gate_blocks_to_pending(gate: Gate) -> bool:
    """mirror of ``no_terminal_when_incomplete`` read as the state-machine
    rule: any false gate forces the pending status, no terminal effect."""
    return not gate.terminal()


class FindingKind:
    ESTABLISHED = "ESTABLISHED"
    ADVERSE_EFFECT = "ADVERSE_EFFECT"
    LAWYER_OPINION = "LAWYER_OPINION"
    COURT_JUDGMENT = "COURT_JUDGMENT"


@dataclass(frozen=True)
class Finding:
    """mirror of ``FullMath.Burden.Finding``. The four kinds are distinct
    constructors: a lawyer's conditional opinion and a court judgment are
    never interchangeable (``opinion_not_judgment``)."""

    kind: str
    fact_id: int | None = None
    assumption_id: int | None = None

    @staticmethod
    def established(fact_id: int) -> "Finding":
        return Finding(FindingKind.ESTABLISHED, fact_id=fact_id)

    @staticmethod
    def adverse_effect(fact_id: int) -> "Finding":
        return Finding(FindingKind.ADVERSE_EFFECT, fact_id=fact_id)

    @staticmethod
    def lawyer_opinion(assumption_id: int) -> "Finding":
        return Finding(FindingKind.LAWYER_OPINION, assumption_id=assumption_id)

    @staticmethod
    def court_judgment(assumption_id: int) -> "Finding":
        return Finding(FindingKind.COURT_JUDGMENT, assumption_id=assumption_id)

    def as_court_judgment(self) -> "Finding":
        """Forbidden conversion: mirror of ``opinion_not_judgment``. Raises
        unconditionally — the engine layer cannot convert a lawyer opinion
        into a judgment (and no other Finding kind converts either)."""
        raise TypeError("opinion_not_judgment:constructor_conversion_forbidden")

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "fact_id": self.fact_id, "assumption_id": self.assumption_id}


ASSESSMENT_INCOMPLETE = "INCOMPLETE"
ASSESSMENT_COMPLETED_UNPROVEN = "COMPLETED_UNPROVEN"
ASSESSMENT_COMPLETED_MET = "COMPLETED_MET"


def adverse_of(assessment: str, adverse: str) -> str | None:
    """mirror of ``adverseOf``: an unproven completed assessment declares its
    adverse effect (``unproven_declares_adverse``) — a declared effect on the
    failing party, never a historical negation of the fact; an incomplete
    assessment declares nothing (``incomplete_declares_nothing``)."""
    if assessment == ASSESSMENT_COMPLETED_UNPROVEN:
        return adverse
    return None


# ---------------------------------------------------------------------------
# C05 — conditional consequence isolation (Composition/DomainChains.lean)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CondRuling:
    """mirror of ``FullMath.Composition.CondRuling``: conditional conclusions
    tagged with their assumption id, and court acts as a separate constructor
    the shared engine never emits."""

    kind: str  # "conditional" | "courtAct"
    assumption_id: int
    conclusion: str | None = None

    @staticmethod
    def conditional(assumption_id: int, conclusion: str) -> "CondRuling":
        return CondRuling("conditional", assumption_id, conclusion)

    @staticmethod
    def court_act(assumption_id: int) -> "CondRuling":
        return CondRuling("courtAct", assumption_id)


def run_chain(policy: str, ids: Iterable[int]) -> list[CondRuling]:
    """mirror of ``runChain``: the shared engine maps assumption ids plus a
    named policy to conditional conclusions ONLY. The policy string is the
    only domain input (``policy_is_the_only_domain_input``)."""
    return [CondRuling.conditional(i, policy) for i in ids]


def chain_carries_ids(policy: str, ids: Sequence[int], rulings: Sequence[CondRuling]) -> bool:
    """mirror of ``chain_carries_ids``: every ruling is conditional and carries
    one of the declared assumption ids."""
    return all(
        r.kind == "conditional" and r.assumption_id in ids and r.conclusion == policy
        for r in rulings
    )


def chain_generates_no_court(rulings: Sequence[CondRuling]) -> bool:
    """mirror of ``chain_generates_no_court``: the engine never generates
    court acts; conditional opinions never become adjudicated facts."""
    return all(r.kind != "courtAct" for r in rulings)


def policy_is_the_only_domain_input(pol1: str, pol2: str, i: int) -> bool:
    """mirror of ``policy_is_the_only_domain_input``: different named policies
    give different conditional labels for the same assumption id. Premise
    pol1 ≠ pol2 is asserted, mirroring the theorem's hypothesis."""
    if pol1 == pol2:
        raise AssertionError("policy_hypothesis_violated:pol1_equals_pol2")
    return CondRuling.conditional(i, pol1) != CondRuling.conditional(i, pol2)


# ---------------------------------------------------------------------------
# DOCUMENT_DELIVERY — byte grammar and lens laws (Document/ByteSyntax.lean)
# ---------------------------------------------------------------------------

QUOTE_BYTE = '"'
ESCAPE_BYTE = "\\"


def is_plain(segment: str) -> bool:
    """mirror of ``Plain``: neither delimiter byte occurs in the segment.
    Everything else (including free CJK prose) is out of the supported
    grammar and must be delivered as unformalized content."""
    return QUOTE_BYTE not in segment and ESCAPE_BYTE not in segment


def render_l(segment: str) -> str:
    """mirror of ``renderL``: wrap a segment in the canonical quote bytes."""
    return QUOTE_BYTE + segment + QUOTE_BYTE


def _parse_go(rest: str, acc: str) -> tuple[str, str] | None:
    # mirror of parseGo: none on a stray escape byte, closes on the quote
    for index, char in enumerate(rest):
        if char == ESCAPE_BYTE:
            return None
        if char == QUOTE_BYTE:
            return (acc + rest[:index], rest[index + 1 :])
    return None


def parse_l(payload: str) -> tuple[str, str] | None:
    """mirror of ``parseL``: parse a quoted segment; None unless the payload
    opens with the quote byte and closes before any stray escape byte."""
    if not payload:
        return None
    if payload[0] == ESCAPE_BYTE:
        return None
    if payload[0] == QUOTE_BYTE:
        return _parse_go(payload[1:], "")
    return None


def parse_render_roundtrip(segment: str) -> bool:
    """mirror of ``parse_render_roundtrip`` /
    ``root_DOCUMENT_DELIVERY``: parse(render(x)) = x for plain x."""
    if not is_plain(segment):
        return False
    parsed = parse_l(render_l(segment))
    return parsed is not None and parsed[0] == segment and parsed[1] == ""


# --- the key-value document (Doc) and its lens laws -------------------------

Doc = tuple[tuple[str, str], ...]


def doc_get(document: Doc, key: str) -> str | None:
    """mirror of ``docGet`` (lookup): most recent binding wins."""
    for key_, value in reversed(document):
        if key_ == key:
            return value
    return None


def erase_key(document: Doc, key: str) -> Doc:
    """mirror of ``eraseKey``."""
    return tuple((k, v) for (k, v) in document if k != key)


def doc_put(document: Doc, key: str, value: str) -> Doc:
    """mirror of ``docPut``: prepend the binding, erase prior ones."""
    return ((key, value),) + erase_key(document, key)


def doc_put_put(document: Doc, key: str, value: str, value2: str) -> bool:
    """mirror of ``docPut_docPut`` (putput): the last put to a key wins."""
    return doc_put(doc_put(document, key, value), key, value2) == doc_put(document, key, value2)


def erase_key_idempotent(document: Doc, key: str) -> bool:
    """mirror of ``eraseKey_idem``."""
    return erase_key(erase_key(document, key), key) == erase_key(document, key)


def erase_after_put(document: Doc, key: str, value: str) -> bool:
    """mirror of ``eraseKey_docPut``: put then erase erases the base doc."""
    return erase_key(doc_put(document, key, value), key) == erase_key(document, key)


def doc_put_commutes(document: Doc, key1: str, value1: str, key2: str, value2: str) -> bool:
    """Put/put commutativity at the map level (the user-visible lens
    semantics) for distinct keys. As ordered lists the two results differ in
    binding order; as documents (doc_get per key) they agree, which is the
    property the concurrent-finalization reconciliation relies on."""
    left = doc_put(doc_put(document, key1, value1), key2, value2)
    right = doc_put(doc_put(document, key2, value2), key1, value1)
    keys = {k for k, _ in left} | {k for k, _ in right}
    return all(doc_get(left, k) == doc_get(right, k) for k in keys)


def unique_keys(document: Doc) -> bool:
    """mirror of ``UniqueKeys``: pairwise distinct firsts."""
    seen: set[str] = set()
    for key, _ in document:
        if key in seen:
            return False
        seen.add(key)
    return True


def reject_duplicate_key(document: Doc, key: str, value: str) -> None:
    """mirror of ``unique_keys_reject_duplicate``: appending a second binding
    for a bound key breaks uniqueness — raise, do not accept."""
    if any(k == key for k, _ in document):
        raise ValueError("unique_keys_reject_duplicate:duplicate_key_forbidden")


def observer_outside_closure(
    observer: Callable[[Doc], str], document: Doc, key: str, value: str
) -> bool:
    """mirror of ``observer_outside_closure``: an observer independent of key
    (i.e. a function of the eraseKey image only) is unchanged by putting key.
    The independence hypothesis is verified for the given observer first."""
    def erase_image(d: Doc) -> Doc:
        return erase_key(d, key)

    observed: dict[bytes, str] = {}
    for probe in (document, doc_put(document, key, value), erase_key(document, "zzz-probe")):
        observed[canonical_json([list(p) for p in erase_image(probe)])] = observer(probe)
    if len(set(observed.values())) != 1:
        return False  # observer actually depends on key: hypothesis violated
    return observer(doc_put(document, key, value)) == observer(document)
