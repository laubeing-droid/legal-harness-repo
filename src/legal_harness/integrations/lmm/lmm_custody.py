"""Custody of math-bound artifacts (ROOT07 task 1).

Every artifact the harness receives, stores or forwards through this path
carries the math repository's identity fingerprint
(:class:`~legal_harness.integrations.lmm.lmm_contracts.MathIdentity` —
commit + tree + lean toolchain + lake manifest). Any identity change
invalidates cached conclusions instead of serving them (B07 /
``version_change_invalidates``). Evidence increments are append-only per
observation id: a resubmission never updates twice, a conflicting value
never overwrites, and exclusion of an id leaves no residue in derived
features (P04, ``EvidenceIdentity.lean``).

Storage reuses the harness CAS (content-addressed, hash-verified); the
ledger bookkeeping lives beside it in a sidecar JSON so custody stays a
pure addition over existing state.
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Callable, Sequence

from ...runtime.protocol import atomic_write_bytes, canonical_json, sha256_hex
from ...state.cas_store import CASStore
from .lmm_contracts import (
    EvidenceLedger,
    IdentityBoundCache,
    MathIdentity,
    Obs,
)
from .lmm_source import MathSubjectError, verify_subject


class CustodyError(RuntimeError):
    pass


class CustodyStale(MathSubjectError):
    """The recorded math identity of an artifact does not match the currently
    resolved subject: the artifact stays but its derived conclusions are
    invalidated (B07), and callers must not consume them."""


def _identity_bytes(identity: MathIdentity) -> bytes:
    return canonical_json(identity.as_dict())


class CustodyLedger:
    """Fingerprint-carrying artifact and evidence ledger over the CAS."""

    SCHEMA = "lmm-custody/1"

    def __init__(self, state_root: Path, identity: MathIdentity | None = None) -> None:
        self.state_root = state_root
        self.cas = CASStore(state_root / "cas")
        self.path = state_root / "custody.json"
        self.cache = IdentityBoundCache()
        self.evidence = EvidenceLedger()
        self._identity = identity
        self._state: dict[str, object] = {
            "schema_version": self.SCHEMA,
            "artifacts": {},
            "evidence_events": [],
            "invalidations": [],
        }
        if self.path.is_file():
            self._state = json.loads(self.path.read_text(encoding="utf-8"))
            self._restore_evidence()

    def _restore_evidence(self) -> None:
        """Rebuild the in-memory evidence ledger from persisted accepted
        increments (values persisted as exact rational strings)."""
        events = self._state.get("evidence_events")
        if not isinstance(events, list):
            return
        accepted: list[Obs] = []
        seen: set[int] = set()
        for event in events:
            if event.get("outcome") != "ACCEPTED":
                continue
            obs = Obs(int(event["obs_id"]), Fraction(str(event["accepted_value"])))
            if obs.id not in seen:
                seen.add(obs.id)
                accepted.append(obs)
        self.evidence.restore(accepted)

    # -- identity binding (B07) -----------------------------------------

    @property
    def identity(self) -> MathIdentity:
        if self._identity is None:
            raise CustodyError("custody_identity_unbound")
        return self._identity

    def bind_subject(self, math_repo_root: Path) -> MathIdentity:
        """Bind custody to the resolved math subject at the fixed ref. The
        subject is re-verified from the checkout itself, never trusted from
        the caller."""
        identity = verify_subject(math_repo_root)
        prior = self._identity
        self._identity = identity
        if prior is not None and prior.cache_key != identity.cache_key:
            events = self._state.setdefault("invalidations", [])
            assert isinstance(events, list)
            events.append(
                {
                    "kind": "math_identity_changed",
                    "from_fingerprint": prior.fingerprint(),
                    "to_fingerprint": identity.fingerprint(),
                    "effect": "cache_invalidated_b07_version_change_invalidates",
                }
            )
            self.cache = IdentityBoundCache()  # certificates never cross versions
            self._persist()
        return identity

    def cache_conclusion(self, key: str, value: object) -> None:
        self.cache.put(self.identity, key, value)
        self._persist()

    def cached_conclusion(self, key: str) -> object:
        return self.cache.get(self.identity, key)

    # -- artifact custody -------------------------------------------------

    def receive_artifact(self, artifact_id: str, content: bytes) -> dict[str, object]:
        """Receive an artifact under the current math identity: CAS-stored,
        hash-bound, fingerprint-carrying. Re-receiving the same artifact id
        with identical bytes is a no-op (content addressing); different bytes
        under the same artifact id are refused — custody is append-only,
        corrections arrive as new artifact ids."""
        identity = self.identity
        digest = sha256_hex(content)
        cas_record = self.cas.put_bytes(content)
        artifacts = self._state.setdefault("artifacts", {})
        assert isinstance(artifacts, dict)
        prior = artifacts.get(artifact_id)
        if prior is not None:
            record = dict(prior)  # type: ignore[arg-type]
            if record["sha256"] == digest:
                return record  # same bytes: no second update
            raise CustodyError(f"custody_artifact_id_reuse_refused:{artifact_id}")
        record = {
            "artifact_id": artifact_id,
            "sha256": cas_record["sha256"],
            "bytes": cas_record["bytes"],
            "math_identity": identity.as_dict(),
            "math_identity_fingerprint": identity.fingerprint(),
        }
        artifacts[artifact_id] = record
        self._persist()
        return record

    def forward_artifact(self, artifact_id: str, current_identity: MathIdentity) -> dict[str, object]:
        """Forward a custodied artifact only if its math identity still matches
        the current subject; otherwise raise CustodyStale (B07 invalidation)."""
        artifacts = self._state.get("artifacts", {})
        assert isinstance(artifacts, dict)
        record = artifacts.get(artifact_id)
        if record is None:
            raise CustodyError(f"custody_artifact_missing:{artifact_id}")
        stored = MathIdentity(
            commit=record["math_identity"]["commit"],  # type: ignore[index]
            tree=record["math_identity"]["tree"],  # type: ignore[index]
            lean_toolchain_sha256=record["math_identity"]["lean_toolchain_sha256"],  # type: ignore[index]
            lake_manifest_sha256=record["math_identity"]["lake_manifest_sha256"],  # type: ignore[index]
            repository=record["math_identity"].get("repository", ""),  # type: ignore[union-attr]
            run_id=record["math_identity"].get("run_id", ""),  # type: ignore[union-attr]
            attempt=record["math_identity"].get("attempt", ""),  # type: ignore[union-attr]
        )
        if stored.cache_key != current_identity.cache_key:
            raise CustodyStale(stored, current_identity)
        payload = dict(record)  # type: ignore[arg-type]
        payload["content_sha256"] = record["sha256"]  # type: ignore[index]
        return payload

    def read_artifact(self, artifact_id: str) -> bytes:
        artifacts = self._state.get("artifacts", {})
        assert isinstance(artifacts, dict)
        record = artifacts.get(artifact_id)
        if record is None:
            raise CustodyError(f"custody_artifact_missing:{artifact_id}")
        return self.cas.read_bytes(str(record["sha256"]))  # type: ignore[arg-type]

    # -- evidence increments (P04) ---------------------------------------

    def submit_evidence(self, obs_id: int, value: Fraction | int | str) -> dict[str, object]:
        event = self.evidence.submit(Obs.of(obs_id, value))
        self._state["evidence_events"] = list(self.evidence.events())
        self._persist()
        return event

    def evidence_total(self) -> Fraction:
        return self.evidence.total()

    def derived_feature_after_exclusion(
        self, excluded_id: int, feature: Callable[[Sequence[Obs]], object]
    ) -> object:
        """Delete-by-exclusion: derived features over the retained set. The
        ledger never stores the excluded id in any derived output
        (``exclusion_no_langer``)."""
        return self.evidence.derived_feature_excluding(excluded_id, feature)

    # -- persistence ------------------------------------------------------

    def _persist(self) -> None:
        self._state["math_identity"] = (
            self._identity.as_dict() if self._identity is not None else None
        )
        atomic_write_bytes(self.path, canonical_json(self._state))
