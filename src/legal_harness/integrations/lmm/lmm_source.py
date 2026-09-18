"""Resolution and verification of the pinned legal-math-modeling subject.

The integration consumes the math repository at a FIXED ref
(``5084f25e69ae27332404dc9f341a61d46ef0fc53``, the full-release subject of
run 34797682659). Two identities are kept strictly apart (08-MATH-DOWNSTREAM):

* the SEMANTIC SUBJECT S = (commit, tree, lean-toolchain-sha256,
  lake-manifest-sha256) — pinned constants below;
* the EVIDENCE E = (repository, run_id, attempt, artifact identity/digest) —
  registered observations of CI runs of that same subject.

Resolution order (H-04):

1. ``LH_MATH_MODELING_ROOT`` — an existing checkout (build/acceptance). Its
   HEAD, tree and the pinned files' HEAD-blob digests are verified against
   the pinned subject; the worktree's own state (dirty flag + on-disk
   digests) is recorded separately — a correct HEAD never silently stands in
   for the files a tool actually reads off disk.
2. a cached clone of ``https://github.com/laubeing-droid/legal-math-modeling``
   pinned to the same commit (CI and fresh machines; the repository is public).
3. the product-shipped minimal contract asset
   (``rules/math-subject-evidence.json``) — offline production use: no git,
   no clone, no network per case. It pins the semantic subject and registers
   the CI evidence runs (B-01); it never grants the local-FINAL-contract
   guarantee layer, which only a verified checkout's evidence files can.

The FINAL contract JSON files are NOT committed to the math repository
(``work/`` is ignored there). Their evidence states are distinguished
explicitly (H-04): ``evidence_missing`` (normal CI case — no guarantee is
granted from it), ``evidence_mismatch`` (present but invalid: the dependent
guarantee layer must be refused) and ``evidence_verified``. Ordinary
non-formal work is never globally blocked by a missing evidence file.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lmm_contracts import MathIdentity

PINNED_COMMIT = "5084f25e69ae27332404dc9f341a61d46ef0fc53"
PINNED_TREE = "184a766a2d22b1c4be31bb119e4b82b76f0be540"
PINNED_TOOLCHAIN_SHA256 = "54727eec5cba149c18842e6deb5c41b369d66455c93ce135d7d5347c782b2325"
PINNED_MANIFEST_SHA256 = "7230ea7eeaf37899cdf17d1c878e853e3650d276e6ec6b7f1d2f4c841952963e"
PINNED_RUN_ID = "34797682659"
PINNED_ATTEMPT = "1"
MATH_REMOTE = "https://github.com/laubeing-droid/legal-math-modeling.git"

TOOLCHAIN_RELATIVE = Path("proofs/lean/juris_lean/lean-toolchain")
MANIFEST_RELATIVE = Path("proofs/lean/juris_lean/lake-manifest.json")
FINAL_DIR_RELATIVE = Path("work/full-math/FINAL")

ENV_ROOT = "LH_MATH_MODELING_ROOT"

# ---------------------------------------------------------------------------
# Registered CI evidence (B-01): same semantic subject, distinct runs.
#
# The original pinned evidence (run 34797682659) is preserved byte-for-byte;
# run 35124268367 is a supplementary same-subject observation recorded
# SEPARATELY (single-listed, never overwriting the original record and never
# re-pinning the semantic subject). A run-only change carries no semantic
# cache invalidation.
# ---------------------------------------------------------------------------

REGISTERED_EVIDENCE: tuple[dict[str, Any], ...] = (
    {
        "run_id": PINNED_RUN_ID,
        "attempt": PINNED_ATTEMPT,
        "role": "original_pinned_evidence",
        "action": "preserve_original_documents_and_hashes",
    },
    {
        "run_id": "35124268367",
        "attempt": "1",
        "role": "supplementary_same_subject",
        "workflow_status": "success",
        "completed_at_utc": "2026-09-16T16:56:34Z",
        "artifact": {
            "name": "full-math-completion-35124268367-1",
            "id": "10458606882",
            "zip_sha256": "d6b571a8a538ed9f6b03813b107bab3d44b62a0a81c3a62cffe9486ac745e3cf",
            "bytes_independently_downloaded": False,
        },
        "observed_via": ["run API", "job summaries", "mathematics-completion job log", "final-gate job log"],
        "action": "record_new_evidence_separately_no_semantic_repin",
    },
)
REGISTERED_RUNS: dict[str, dict[str, Any]] = {
    str(entry["run_id"]): entry for entry in REGISTERED_EVIDENCE
}

EVIDENCE_MISSING = "evidence_missing"
EVIDENCE_MISMATCH = "evidence_mismatch"
EVIDENCE_VERIFIED = "evidence_verified"

EVIDENCE_ASSET_SCHEMA = "math-subject-evidence/2"
EVIDENCE_ASSET_RELATIVE = Path("rules/math-subject-evidence.json")


class MathSubjectError(RuntimeError):
    pass


@dataclass(frozen=True)
class FinalContractEvidence:
    """Four-state evidence result for the checkout's FINAL contract files
    (H-04). ``status`` is one of ``evidence_missing`` / ``evidence_mismatch``
    / ``evidence_verified``; the caller decides which guarantee layer each
    state supports instead of collapsing them into one boolean."""

    status: str
    fingerprints: dict[str, str]
    per_file: dict[str, dict[str, Any]]

    @property
    def consistent(self) -> bool:
        """Legacy boolean view kept for old receipts: missing files are the
        normal CI case (reported, not an error); only a mismatch is
        inconsistent."""
        return self.status != EVIDENCE_MISMATCH


@dataclass(frozen=True)
class MathSubject:
    identity: MathIdentity
    root: Path | None
    contract_fingerprints: dict[str, str]  # filename -> sha256 (when locally present)
    contract_subject_consistent: bool
    contract_evidence_status: str = ""
    verification_basis: str = "checkout_blob_verified"
    worktree: dict[str, dict[str, Any]] = field(default_factory=dict)
    registered_evidence: tuple[dict[str, Any], ...] = ()


def pinned_identity() -> MathIdentity:
    return MathIdentity(
        commit=PINNED_COMMIT,
        tree=PINNED_TREE,
        lean_toolchain_sha256=PINNED_TOOLCHAIN_SHA256,
        lake_manifest_sha256=PINNED_MANIFEST_SHA256,
        run_id=PINNED_RUN_ID,
        attempt=PINNED_ATTEMPT,
    )


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise MathSubjectError(f"git_failed:{args[0]}:{proc.stderr.strip()[:200]}")
    return proc.stdout.strip()


def _git_raw(root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True
    )
    if proc.returncode != 0:
        raise MathSubjectError(
            f"git_failed:{args[0]}:{proc.stderr.decode('utf-8', errors='replace').strip()[:200]}"
        )
    return proc.stdout


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_blob_sha256(root: Path, relative: Path) -> str:
    """Digest of the FIXED SOURCE — the HEAD blob of the pinned file. This is
    what the pinned constants pin, and it is immune to checkout line-ending
    normalization (autocrlf) that changes on-disk bytes without changing the
    subject."""
    return hashlib.sha256(
        _git_raw(root, "show", f"HEAD:{relative.as_posix()}")
    ).hexdigest()


def worktree_file_status(root: Path) -> dict[str, dict[str, Any]]:
    """Per pinned file: HEAD-blob digest (the fixed source), the actual
    on-disk digest and whether the worktree is clean for that file. A dirty
    worktree is recorded, never silently ignored (08-MATH-DOWNSTREAM: a
    correct HEAD does not vouch for unread committed files a tool reads)."""
    status: dict[str, dict[str, Any]] = {}
    for relative in (TOOLCHAIN_RELATIVE, MANIFEST_RELATIVE):
        path = root / relative
        dirty = _git_raw(
            root, "status", "--porcelain", "--", relative.as_posix()
        )
        status[relative.as_posix()] = {
            "blob_sha256": _git_blob_sha256(root, relative),
            "worktree_sha256": _sha256_file(path) if path.is_file() else None,
            "worktree_clean": not dirty.strip(),
        }
    return status


def verify_subject(root: Path) -> MathIdentity:
    """Verify HEAD/tree/pinned-file blobs of a checkout against the pinned
    subject. Any mismatch raises — the fixed ref is the whole point. The
    fixed source of the file digests is the HEAD blob; the worktree's own
    state is recorded separately by ``worktree_file_status``."""
    head = _git(root, "rev-parse", "HEAD")
    if head != PINNED_COMMIT:
        raise MathSubjectError(f"math_commit_mismatch:{head}")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    if tree != PINNED_TREE:
        raise MathSubjectError(f"math_tree_mismatch:{tree}")
    for relative, expected in (
        (TOOLCHAIN_RELATIVE, PINNED_TOOLCHAIN_SHA256),
        (MANIFEST_RELATIVE, PINNED_MANIFEST_SHA256),
    ):
        blob = _git_blob_sha256(root, relative)
        if blob != expected:
            raise MathSubjectError(f"math_subject_hash_mismatch:{relative.as_posix()}:{blob}")
    return pinned_identity()


def _clone_pinned(cache_root: Path) -> Path:
    target = cache_root / "legal-math-modeling"
    if not (target / ".git").exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["git", "clone", "--no-checkout", MATH_REMOTE, str(target)],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise MathSubjectError(f"math_clone_failed:{proc.stderr.strip()[:200]}")
    _git(target, "fetch", "--no-tags", "origin", PINNED_COMMIT)
    _git(target, "checkout", "--detach", PINNED_COMMIT)
    return target


def _subject_block(payload: dict[str, Any], subject_path: str) -> dict[str, Any] | None:
    if subject_path == "mathematics":
        mathematics = payload.get("mathematics")
        subject = mathematics.get("subject") if isinstance(mathematics, dict) else None
    else:
        subject = payload.get("subject")
    return subject if isinstance(subject, dict) else None


def load_final_contracts(root: Path) -> FinalContractEvidence:
    """Verify the local FINAL contract files when present (H-04 four-state).

    Each file is hashed, parsed, and checked for its declared status, its
    semantic subject (commit/tree/toolchain/manifest against the pinned
    constants) and its evidence identity (run/attempt against the REGISTERED
    evidence set — not just the original constants, since B-01 registered a
    supplementary same-subject run). Missing files are the normal CI case
    (``work/`` is not committed): ``evidence_missing`` grants no guarantee
    and blocks nothing by itself.
    """
    expectations = {
        "EXPORT_CONTRACT.json": ("mathematics", "READY_FOR_LATER_INTEGRATION_DESIGN"),
        "MATH_COMPLETION.json": ("subject", "MATH_BUILD_COMPLETE"),
    }
    fingerprints: dict[str, str] = {}
    per_file: dict[str, dict[str, Any]] = {}
    found_any = False
    mismatch = False
    for name, (subject_path, expected_status) in expectations.items():
        path = root / FINAL_DIR_RELATIVE / name
        if not path.is_file():
            per_file[name] = {"state": "missing"}
            continue
        found_any = True
        fingerprints[name] = _sha256_file(path)
        record: dict[str, Any] = {"state": "present", "sha256": fingerprints[name]}
        per_file[name] = record
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            record["state"] = "unreadable"
            mismatch = True
            continue
        if not isinstance(payload, dict) or payload.get("status") != expected_status:
            record["state"] = "status_mismatch"
            record["expected_status"] = expected_status
            mismatch = True
            continue
        subject = _subject_block(payload, subject_path)
        if subject is None:
            record["state"] = "subject_block_invalid"
            mismatch = True
            continue
        run_id = str(subject.get("run_id") or "")
        attempt = str(subject.get("attempt") or "")
        registered = REGISTERED_RUNS.get(run_id)
        if (
            subject.get("commit") != PINNED_COMMIT
            or subject.get("tree") != PINNED_TREE
            or subject.get("lean_toolchain_sha256") != PINNED_TOOLCHAIN_SHA256
            or subject.get("lake_manifest_sha256") != PINNED_MANIFEST_SHA256
            or registered is None
            or attempt != str(registered.get("attempt"))
        ):
            record["state"] = "subject_or_evidence_mismatch"
            record["observed"] = {
                "commit": subject.get("commit"),
                "tree": subject.get("tree"),
                "lean_toolchain_sha256": subject.get("lean_toolchain_sha256"),
                "lake_manifest_sha256": subject.get("lake_manifest_sha256"),
                "run_id": run_id,
                "attempt": attempt,
            }
            mismatch = True
            continue
        record["state"] = "verified"
        record["evidence_run_id"] = run_id
        record["evidence_attempt"] = attempt
    status = (
        EVIDENCE_MISSING if not found_any
        else EVIDENCE_MISMATCH if mismatch
        else EVIDENCE_VERIFIED
    )
    return FinalContractEvidence(
        status=status, fingerprints=fingerprints, per_file=per_file
    )


def evidence_asset_path() -> Path:
    """Repository location of the product-shipped minimal contract asset."""
    return Path(__file__).resolve().parents[4] / EVIDENCE_ASSET_RELATIVE


def load_registered_evidence(path: Path | None = None) -> dict[str, Any]:
    """Load and cross-check the shipped minimal contract asset (H-04/B-01).

    The asset pins the semantic subject and registers the CI evidence runs —
    the original pinned run AND the supplementary same-subject run with its
    artifact digest. It is validated against the pinned constants here; any
    drift is a hard error. The asset is a recorded observation registry, not
    a runtime certificate: it grants offline subject identity and evidence
    bookkeeping, never the local-FINAL-contract guarantee layer.
    """
    asset_path = path if path is not None else evidence_asset_path()
    try:
        payload = json.loads(asset_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MathSubjectError(f"math_evidence_asset_unavailable:{error}") from error
    if not isinstance(payload, dict) or payload.get("schema_version") != EVIDENCE_ASSET_SCHEMA:
        raise MathSubjectError("math_evidence_asset_schema_invalid")
    subject = payload.get("semantic_subject")
    if not isinstance(subject, dict) or (
        subject.get("commit") != PINNED_COMMIT
        or subject.get("tree") != PINNED_TREE
        or subject.get("lean_toolchain_sha256") != PINNED_TOOLCHAIN_SHA256
        or subject.get("lake_manifest_sha256") != PINNED_MANIFEST_SHA256
    ):
        raise MathSubjectError("math_evidence_asset_subject_mismatch")
    registered = payload.get("registered_evidence")
    if not isinstance(registered, list):
        raise MathSubjectError("math_evidence_asset_registry_invalid")
    by_run = {}
    for entry in registered:
        if not isinstance(entry, dict) or not isinstance(entry.get("run_id"), str):
            raise MathSubjectError("math_evidence_asset_registry_invalid")
        by_run[entry["run_id"]] = entry
    for entry in REGISTERED_EVIDENCE:
        asset_entry = by_run.get(str(entry["run_id"]))
        if asset_entry is None or str(asset_entry.get("attempt")) != str(entry["attempt"]):
            raise MathSubjectError(
                f"math_evidence_asset_run_missing:{entry['run_id']}"
            )
        asset_artifact = asset_entry.get("artifact") or {}
        pinned_artifact = entry.get("artifact") or {}
        if pinned_artifact and asset_artifact.get("zip_sha256") != pinned_artifact.get("zip_sha256"):
            raise MathSubjectError(
                f"math_evidence_asset_artifact_mismatch:{entry['run_id']}"
            )
    return payload


def resolve_subject(
    cache_root: Path | None = None,
    *,
    evidence_asset: Path | None = None,
) -> MathSubject:
    """Resolve the pinned math subject (H-04).

    Preference order: ``LH_MATH_MODELING_ROOT`` checkout → cached clone
    pinned to the fixed commit (both fully blob-verified, worktree state
    recorded) → the product-shipped minimal contract asset (offline
    production path: no per-case git/clone dependency). The asset path is
    honest about its basis: it never claims a checkout was verified and
    never grants the FINAL-contract evidence layer.
    """
    env_root = os.environ.get(ENV_ROOT, "").strip()
    if env_root:
        root = Path(env_root)
        if not root.is_dir():
            raise MathSubjectError(f"math_root_missing:{env_root}")
        return _resolve_from_checkout(root)
    if cache_root is not None:
        return _resolve_from_checkout(_clone_pinned(cache_root))
    load_registered_evidence(evidence_asset)
    return MathSubject(
        identity=pinned_identity(),
        root=None,
        contract_fingerprints={},
        contract_subject_consistent=True,
        contract_evidence_status=EVIDENCE_MISSING,
        verification_basis="local_evidence_asset",
        worktree={},
        registered_evidence=REGISTERED_EVIDENCE,
    )


def _resolve_from_checkout(root: Path) -> MathSubject:
    identity = verify_subject(root)
    evidence = load_final_contracts(root)
    return MathSubject(
        identity=identity,
        root=root,
        contract_fingerprints=evidence.fingerprints,
        contract_subject_consistent=evidence.consistent,
        contract_evidence_status=evidence.status,
        verification_basis="checkout_blob_verified",
        worktree=worktree_file_status(root),
        registered_evidence=REGISTERED_EVIDENCE,
    )
