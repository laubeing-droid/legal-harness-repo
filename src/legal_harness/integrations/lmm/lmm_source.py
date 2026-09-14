"""Resolution and verification of the pinned legal-math-modeling subject.

The integration consumes the math repository at a FIXED ref
(``5084f25e69ae27332404dc9f341a61d46ef0fc53``, the full-release subject of
run 34797682659). Resolution order:

1. ``LH_MATH_MODELING_ROOT`` — an existing checkout (local runs); its HEAD,
   tree, ``lean-toolchain`` and ``lake-manifest.json`` hashes are verified
   against the pinned subject; a mismatch is a hard error, never a warning.
2. a cached clone of ``https://github.com/laubeing-droid/legal-math-modeling``
   pinned to the same commit (CI and fresh machines; the repository is public).

The FINAL contract JSON files are NOT committed to the math repository
(``work/`` is ignored there). When a local checkout carries them they are
hashed into the evidence; their pinned subject constants below are the
authoritative copy inside this repository and are checked against whatever
contract file is found.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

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


class MathSubjectError(RuntimeError):
    pass


@dataclass(frozen=True)
class MathSubject:
    identity: MathIdentity
    root: Path
    contract_fingerprints: dict[str, str]  # filename -> sha256 (when locally present)
    contract_subject_consistent: bool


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


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_subject(root: Path) -> MathIdentity:
    """Verify HEAD/tree/toolchain/manifest of a checkout against the pinned
    subject. Any mismatch raises — the fixed ref is the whole point."""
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
        path = root / relative
        if not path.is_file():
            raise MathSubjectError(f"math_subject_file_missing:{relative.as_posix()}")
        actual = _sha256_file(path)
        if actual != expected:
            raise MathSubjectError(f"math_subject_hash_mismatch:{relative.as_posix()}:{actual}")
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


def load_final_contracts(root: Path) -> tuple[dict[str, str], bool]:
    """Hash the local FINAL contract files when present and check their
    subject block against the pinned subject. Missing files are the normal
    CI case (work/ is not committed); that is reported, not an error.
    EXPORT_CONTRACT.json nests its subject under ``mathematics.subject``
    with status ``READY_FOR_LATER_INTEGRATION_DESIGN``; MATH_COMPLETION.json
    carries a top-level subject with ``MATH_BUILD_COMPLETE``."""
    fingerprints: dict[str, str] = {}
    consistent = True
    expectations = {
        "EXPORT_CONTRACT.json": ("mathematics", "READY_FOR_LATER_INTEGRATION_DESIGN"),
        "MATH_COMPLETION.json": ("subject", "MATH_BUILD_COMPLETE"),
    }
    for name, (subject_path, expected_status) in expectations.items():
        path = root / FINAL_DIR_RELATIVE / name
        if not path.is_file():
            continue
        fingerprints[name] = _sha256_file(path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            consistent = False
            continue
        if not isinstance(payload, dict) or payload.get("status") != expected_status:
            consistent = False
            continue
        if subject_path == "mathematics":
            mathematics = payload.get("mathematics")
            subject = mathematics.get("subject") if isinstance(mathematics, dict) else None
        else:
            subject = payload.get("subject")
        if not isinstance(subject, dict):
            consistent = False
            continue
        if (
            subject.get("commit") != PINNED_COMMIT
            or subject.get("tree") != PINNED_TREE
            or subject.get("lean_toolchain_sha256") != PINNED_TOOLCHAIN_SHA256
            or subject.get("lake_manifest_sha256") != PINNED_MANIFEST_SHA256
            or subject.get("run_id") != PINNED_RUN_ID
        ):
            consistent = False
    return fingerprints, consistent


def resolve_subject(cache_root: Path | None = None) -> MathSubject:
    """Resolve the pinned math subject: prefer ``LH_MATH_MODELING_ROOT``,
    fall back to a cached clone pinned to the fixed commit."""
    env_root = os.environ.get(ENV_ROOT, "").strip()
    if env_root:
        root = Path(env_root)
        if not root.is_dir():
            raise MathSubjectError(f"math_root_missing:{env_root}")
    else:
        if cache_root is None:
            raise MathSubjectError(
                f"math_subject_unavailable:set_{ENV_ROOT}_or_provide_cache_root"
            )
        root = _clone_pinned(cache_root)
    identity = verify_subject(root)
    fingerprints, consistent = load_final_contracts(root)
    return MathSubject(
        identity=identity,
        root=root,
        contract_fingerprints=fingerprints,
        contract_subject_consistent=consistent,
    )
